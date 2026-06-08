from __future__ import annotations

import re
from pathlib import Path

from app.core.config import PlatformConfig
from app.core.executor import SafeExecutor
from app.core.models import Finding, TestResult
from app.core.safety import ensure_safe_test_path, reject_block_device
from app.parsers.fio_parser import parse_fio_json


def build_fio_scenario_name(fio_config: dict, explicit_name: str | None = None) -> str:
    if explicit_name:
        return re.sub(r'[^a-zA-Z0-9_-]+', '_', explicit_name).strip('_').lower() or 'fio_scenario'

    rw = str(fio_config.get('rw', 'randread')).lower()
    bs = str(fio_config.get('bs', '128k')).lower()
    iodepth = int(fio_config.get('iodepth', 1))
    numjobs = int(fio_config.get('numjobs', 1))
    size_mb = int(fio_config.get('size_mb', 0))
    runtime = int(fio_config.get('runtime_seconds', 0))
    return f'{rw}_bs{bs}_qd{iodepth}_jobs{numjobs}_size{size_mb}m_rt{runtime}s'


def run_safe_fio(
    executor: SafeExecutor,
    platform_config: PlatformConfig,
    fio_config: dict,
    target_mountpoint: str,
    scenario_name: str | None = None,
    dry_run: bool = False,
) -> TestResult:
    allowed_rw = {'read', 'write', 'randread', 'randwrite', 'rw', 'randrw'}
    scenario = build_fio_scenario_name(fio_config, scenario_name)
    block_check = reject_block_device(target_mountpoint)
    if not block_check.allowed:
        return TestResult(
            name='fio-safe-performance',
            kind='run',
            status='fail',
            details={'reason': block_check.reason},
            findings=[Finding(severity='fail', category='safety', message=block_check.reason)],
        )

    safe_check = ensure_safe_test_path(target_mountpoint, platform_config.safe_test_dirs)
    if not safe_check.allowed:
        return TestResult(
            name='fio-safe-performance',
            kind='run',
            status='fail',
            details={'reason': safe_check.reason},
            findings=[Finding(severity='fail', category='safety', message=safe_check.reason)],
        )

    target_dir = Path(target_mountpoint)
    filename = str(fio_config.get('filename', 'fio-test.bin'))
    file_path = Path(filename)
    if file_path.is_absolute() or '..' in file_path.parts:
        reason = 'fio filename must stay inside the safe test directory'
        return TestResult(
            name='fio-safe-performance',
            kind='run',
            status='fail',
            details={'reason': reason},
            findings=[Finding(severity='fail', category='safety', message=reason)],
        )
    test_file = target_dir / file_path
    if not dry_run:
        try:
            target_dir.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            reason = f'failed to prepare safe test directory: {exc}'
            return TestResult(
                name='fio-safe-performance',
                kind='run',
                status='fail',
                details={'reason': reason},
                findings=[Finding(severity='fail', category='safety', message=reason)],
            )
    size_mb = min(int(fio_config.get('size_mb', 1024)), platform_config.max_test_file_size_mb)
    runtime = int(fio_config.get('runtime_seconds', 30))
    bs = fio_config.get('bs', '128k')
    rw = fio_config.get('rw', 'randread')
    iodepth = int(fio_config.get('iodepth', 8))
    numjobs = int(fio_config.get('numjobs', 1))
    if rw not in allowed_rw:
        reason = f'unsupported fio rw mode: {rw}'
        return TestResult(
            name='fio-safe-performance',
            kind='run',
            status='fail',
            details={'reason': reason},
            findings=[Finding(severity='fail', category='safety', message=reason)],
        )

    command = (
        'fio '
        f'--name=safe-job --filename={test_file} --size={size_mb}M --rw={rw} --bs={bs} '
        f'--iodepth={iodepth} --numjobs={numjobs} --runtime={runtime} --time_based=1 '
        '--ioengine=libaio --direct=0 --group_reporting=1 --output-format=json'
    )
    result = executor.run(command, timeout=platform_config.fio_timeout_seconds, dry_run=dry_run)
    details = {
        'scenario': scenario,
        'command': ' '.join(result.command),
        'stdout': result.stdout if result.skipped else '',
        'stderr': result.stderr,
        'metrics': parse_fio_json(result.stdout) if result.returncode == 0 and not result.skipped else {},
        'fio_config': {
            'rw': rw,
            'bs': bs,
            'iodepth': iodepth,
            'numjobs': numjobs,
            'size_mb': size_mb,
            'runtime_seconds': runtime,
        },
        'test_file': str(test_file),
    }
    findings = []
    status = 'pass'
    if result.skipped:
        status = 'skipped'
        findings.append(Finding(severity='info', category='fio', message='dry-run only, command not executed'))
    elif result.returncode != 0:
        status = 'warn'
        findings.append(Finding(severity='warn', category='fio', message=result.stderr.strip() or 'fio execution failed'))
    return TestResult(name='fio-safe-performance', kind='run', status=status, details=details, findings=findings)
