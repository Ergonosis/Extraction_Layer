"""Check migration configuration and commands without contacting GCP."""

import os
import subprocess
import sys
from pathlib import Path

import msgspec
import pytest

pytestmark = pytest.mark.usefixtures('disable_coverage')

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def fake_cloud(tmp_path: Path):
    log = tmp_path / 'commands.bin'
    cli = tmp_path / 'gcloud'
    cli.write_text(
        '#!/bin/sh\n'
        'set -eu\n'
        # Argument counts delimit commands; NUL preserves empty arguments and whitespace.
        'printf "%s\\0" "$#" "$@" >> "$CLI_LOG"\n'
        'case "${1-} ${2-} ${3-}" in\n'
        '  "run jobs replace") cp "$4" "$JOB_SPEC" ;;\n'
        'esac\n'
    )
    cli.chmod(0o755)
    (tmp_path / 'python').symlink_to(sys.executable)
    env = {
        **os.environ,
        'PATH': str(tmp_path) + os.pathsep + os.environ['PATH'],
        'CLI_LOG': str(log),
        'JOB_SPEC': str(tmp_path / 'job-spec.json'),
        'SERVICE_ACCOUNT': 'test-runtime@test-project.iam.gserviceaccount.com',
        'GCP_PROJECT_ID': 'test-project',
        'REGION': 'us-central1',
        'CLOUD_SQL_INSTANCE': 'test-project:us-central1:portal-db',
        'IMAGE': 'example/api@sha256:' + 'a' * 64,
    }
    return env, log


def run_script(name, env):
    return subprocess.run(['bash', str(ROOT / 'deploy' / name)], env=env, capture_output=True, text=True, check=False)


def calls(log):
    fields = iter(log.read_bytes().split(b'\0')[:-1])
    commands = []
    for count in fields:
        commands.append([next(fields).decode() for _ in range(int(count))])
    return commands


def test_schema_job_uses_digest_and_waits_for_completion(fake_cloud):
    env, log = fake_cloud
    assert run_script('migrate-portal-database.sh', env).returncode == 0
    deploy, execute = calls(log)
    assert deploy[:3] == ['run', 'jobs', 'replace']
    spec = msgspec.json.decode(Path(env['JOB_SPEC']).read_bytes())
    task = spec['spec']['template']['spec']['template']['spec']
    assert task['containers'][0]['image'] == env['IMAGE']
    assert env['CLOUD_SQL_INSTANCE'] in task['containers'][1]['args']
    assert '--private-ip' in task['containers'][1]['args']
    secret_env = [value for value in task['containers'][0]['env'] if 'valueFrom' in value]
    assert len(secret_env) == 3
    for value in secret_env:
        assert value['valueFrom']['secretKeyRef'] == {'name': value['name'], 'key': 'latest'}
    assert execute[:3] == ['run', 'jobs', 'execute'] and '--wait' in execute
