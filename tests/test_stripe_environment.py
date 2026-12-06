"""Reject Stripe environment/key mismatches before any payment API call."""

import pytest

from src.env import get_stripe_keys


@pytest.mark.parametrize('env,mode', [('sandbox', 'test'), ('production', 'live')])
@pytest.mark.parametrize('secret_type', ['sk', 'rk'])
def test_selects_only_matching_environment(monkeypatch, env, mode, secret_type):
    for candidate, candidate_mode in [('sandbox', 'test'), ('production', 'live')]:
        prefix = f'EXTRACTION_PORTAL_STRIPE_{candidate.upper()}'
        monkeypatch.setenv(f'{prefix}_SECRET', f'{secret_type}_{candidate_mode}_fake')
        monkeypatch.setenv(f'{prefix}_PUBLISHABLE_KEY', f'pk_{candidate_mode}_fake')
        monkeypatch.setenv(f'{prefix}_WEBHOOK_SECRET', f'whsec_{candidate}')
    assert get_stripe_keys(env) == (f'{secret_type}_{mode}_fake', f'pk_{mode}_fake', f'whsec_{env}')


@pytest.mark.parametrize('env,mode', [('sandbox', 'live'), ('production', 'test')])
@pytest.mark.parametrize('suffix,key_type', [('SECRET', 'sk'), ('SECRET', 'rk'), ('PUBLISHABLE_KEY', 'pk')])
def test_rejects_opposite_mode_without_leaking_key(monkeypatch, env, mode, suffix, key_type):
    prefix = f'EXTRACTION_PORTAL_STRIPE_{env.upper()}'
    monkeypatch.delenv(f'{prefix}_SECRET', raising=False)
    monkeypatch.delenv(f'{prefix}_PUBLISHABLE_KEY', raising=False)
    key = f'{key_type}_{mode}_fake_sensitive_value'
    monkeypatch.setenv(f'{prefix}_{suffix}', key)
    with pytest.raises(ValueError, match=f'{prefix}_{suffix}') as exc:
        get_stripe_keys(env)
    assert key not in str(exc.value)
