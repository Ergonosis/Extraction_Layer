"""Resolve the portal origin dynamically from the incoming request."""

from __future__ import annotations

import ipaddress
import time
import urllib.request
from collections.abc import Sequence
from dataclasses import dataclass
from typing import NotRequired, TypedDict, cast

import msgspec
from flask import current_app, has_app_context, has_request_context, request

from src.api.config import Config
from src.env import env_config
from src.log_events import LogEvent
from src.logger import logger


def get_request_origin(*, fallback_to_primary_origin: bool = True):
    allowed_origins = _get_allowed_origins()
    fallback_origin = allowed_origins[0] if allowed_origins else 'http://localhost:5175'

    final_request_origin: str | None = None

    in_request = has_request_context()
    request_attr_key = f'__cached_request_origin__{get_request_origin.__qualname__}'
    if in_request:
        cached_origin: str | None = getattr(request, request_attr_key, None)
        if cached_origin is not None:
            final_request_origin = cached_origin

    if final_request_origin is None:
        final_request_origin = ''
        OriginHeaders = TypedDict(
            'OriginHeaders',
            {
                'X-Forwarded-Host': NotRequired[str],
                'X-Forwarded-Proto': NotRequired[str],
                'request.host': NotRequired[str],
            },
        )
        headers = cast(
            OriginHeaders,
            (
                {k: request.headers.get(k) for k in ['X-Forwarded-Host', 'X-Forwarded-Proto']}
                | {'request.host': request.host}
            )
            if in_request
            else {},
        )

        parsed_origin: str | None = None
        if in_request:
            forwarded_host = (headers.get('X-Forwarded-Host') or '').split(',')[0].strip()
            host = forwarded_host or (request.host or '').strip()
            if host:
                forwarded_proto = (headers.get('X-Forwarded-Proto') or '').split(',')[0].strip().lower()
                scheme = forwarded_proto if forwarded_proto in {'http', 'https'} else (request.scheme or 'http').lower()
                parsed_origin = f'{scheme}://{host}'.rstrip('/')
                if parsed_origin in allowed_origins:
                    final_request_origin = parsed_origin

        # Do not log on GCP internal requests (e.g. liveness probe)
        if (headers.get('request.host') or '').split(':')[0] != '127.0.0.1':
            ip_info = _get_request_ip()
            (logger.warning if ip_info.suspicious_reason else logger.info)(
                f'[{LogEvent.GET_REQUEST_ORIGIN.name}] {final_request_origin or "(untrusted host)"} from {ip_info.final_ip}{" **SUSPICIOUS!**" if ip_info.suspicious_reason else ""}',
                allowed_origins=allowed_origins,
                parsed_origin=parsed_origin,
                **headers,
                **ip_info.headers,
                suspicious_reason=ip_info.suspicious_reason,
            )
        if in_request:
            setattr(request, request_attr_key, final_request_origin)

    if not final_request_origin and fallback_to_primary_origin:
        return fallback_origin
    return final_request_origin


def _get_allowed_origins():
    raw_origins: Sequence[str] = Config.CORS_ORIGINS
    if has_app_context():
        raw_origins = cast(
            Sequence[str],
            current_app.config.get('CORS_ORIGINS') or [],  # pyright: ignore[reportUnknownMemberType]
        )
    return [origin.rstrip('/') for origin in raw_origins if origin]


def get_request_ip():
    return _get_request_ip().final_ip


IpHeaders = TypedDict(
    'IpHeaders',
    {
        'Fastly-Client-IP': NotRequired[str],
        'X-Forwarded-For': NotRequired[str],
        'request.remote_addr': NotRequired[str],
    },
)


@dataclass
class RequestIpInfo:
    final_ip: str | None
    headers: IpHeaders
    suspicious_reason: str | None = None
    """If truthy, this request is suspicious (e.g. coming from direct request, not from official webpage)"""


def _get_request_ip() -> RequestIpInfo:
    in_request = has_request_context()
    request_attr_key = f'__cached_request_ip__{get_request_ip.__qualname__}'
    if in_request:
        cached = getattr(request, request_attr_key, None)
        if cached is not None:
            return cast(RequestIpInfo, cached)

    headers = cast(
        IpHeaders,
        (
            {k: request.headers.get(k) for k in ['Fastly-Client-IP', 'X-Forwarded-For']}
            | {'request.remote_addr': request.remote_addr}
        )
        if in_request
        else {},
    )

    final_ip: str | None = None
    suspicious_reason: str | None = None
    if in_request:
        xff_ips = [ip.strip() for ip in (headers.get('X-Forwarded-For') or '').split(',') if ip.strip()]
        fastly_ip = (headers.get('Fastly-Client-IP') or '').strip() or None
        if xff_ips:
            if fastly_ip:
                if _is_valid_ip(fastly_ip) and len(xff_ips) >= 2 and xff_ips[-2] == fastly_ip:
                    if _is_google_ip(xff_ips[-1]):
                        final_ip = fastly_ip
                    else:
                        suspicious_reason = f'X-Forwarded-For proxy IP ({xff_ips[-1]}) is not in Google IP ranges'
                        final_ip = xff_ips[-1] if _is_valid_ip(xff_ips[-1]) else request.remote_addr
                else:
                    suspicious_reason = 'Fastly-Client-IP does not match X-Forwarded-For proxy chain'
                    final_ip = xff_ips[-1] if _is_valid_ip(xff_ips[-1]) else request.remote_addr
            else:
                final_ip = xff_ips[-1] if _is_valid_ip(xff_ips[-1]) else request.remote_addr
                if len(xff_ips) >= 2 and not _is_valid_ip(xff_ips[0]):
                    suspicious_reason = 'Invalid IP in X-Forwarded-For'
        else:
            if fastly_ip:
                suspicious_reason = 'Fastly-Client-IP present without X-Forwarded-For'
            final_ip = request.remote_addr

    result = RequestIpInfo(final_ip=final_ip, headers=headers, suspicious_reason=suspicious_reason)
    if in_request:
        setattr(request, request_attr_key, result)
    return result


def _is_valid_ip(value: str | None):
    if not value:
        return False
    try:
        ipaddress.ip_address(value)
    except ValueError:
        return False
    return True


def _is_google_ip(value: str | None):
    if not value:
        return False
    try:
        ip = ipaddress.ip_address(value)
    except ValueError:
        return False
    networks = get_google_networks()
    if networks is None:
        return True  # Fallback to TRUE if no google networks data
    return any(ip in net for net in networks)


_GOOGLE_IP_RANGES_URL = 'https://www.gstatic.com/ipranges/goog.json'
_GOOGLE_NETWORKS_TTL_SECONDS = 24 * 60 * 60
_google_networks_cache: tuple[ipaddress.IPv4Network | ipaddress.IPv6Network, ...] | None = None
_google_networks_expires_at: float = 0.0


def get_google_networks():
    if env_config['FLASK_ENV'] != 'production':
        return None

    global _google_networks_cache, _google_networks_expires_at

    now = time.monotonic()
    if _google_networks_cache is not None and now < _google_networks_expires_at:
        return _google_networks_cache

    try:
        with urllib.request.urlopen(_GOOGLE_IP_RANGES_URL, timeout=2) as resp:
            data = msgspec.json.decode(resp.read())
        nets = tuple(
            ipaddress.ip_network(cidr)
            for prefix in data.get('prefixes', [])
            if (cidr := prefix.get('ipv4Prefix') or prefix.get('ipv6Prefix'))
        )
    except Exception:
        return _google_networks_cache

    _google_networks_cache = nets
    _google_networks_expires_at = now + _GOOGLE_NETWORKS_TTL_SECONDS
    return nets
