from __future__ import annotations

import re

from app.core.config import ThresholdConfig
from app.core.executor import SafeExecutor
from app.core.models import Finding, TestResult
from app.parsers.nvme_parser import parse_nvme_id_ctrl, parse_nvme_smart


def _extract_number(value: str | None) -> float | None:
    if not value:
        return None
    match = re.search(r'(-?\d+(?:\.\d+)?)', value)
    if not match:
        return None
    return float(match.group(1))


def _derive_status(findings: list[Finding]) -> str:
    if any(item.severity == 'fail' for item in findings):
        return 'fail'
    if any(item.severity == 'warn' for item in findings):
        return 'warn'
    return 'pass'


def collect_nvme(
    executor: SafeExecutor,
    target_device: str,
    thresholds: ThresholdConfig,
    device_info: dict[str, object] | None = None,
) -> TestResult:
    smart = executor.run(f'nvme smart-log {target_device}')
    identify = executor.run(f'nvme id-ctrl {target_device}')
    smart_log = parse_nvme_smart(smart.stdout) if smart.returncode == 0 else {'raw_error': smart.stderr}
    identify_info = parse_nvme_id_ctrl(identify.stdout) if identify.returncode == 0 else {'raw_error': identify.stderr}
    details = {
        'target_device': target_device,
        'device_info': device_info or {},
        'smart_log': smart_log,
        'identify': identify_info,
    }
    findings: list[Finding] = []
    if smart.returncode != 0 or identify.returncode != 0:
        findings.append(Finding(severity='warn', category='nvme', message='nvme command failed or is unavailable'))
    else:
        critical_warning = _extract_number(smart_log.get('critical_warning'))
        temperature = _extract_number(smart_log.get('temperature'))
        percentage_used = _extract_number(smart_log.get('percentage_used'))
        media_errors = _extract_number(smart_log.get('media_errors'))
        error_entries = _extract_number(smart_log.get('num_err_log_entries'))

        if critical_warning and critical_warning > 0:
            findings.append(Finding(severity='fail', category='nvme', message='NVMe critical warning is non-zero'))
        if temperature is not None and temperature >= thresholds.nvme_temperature_warn_c:
            findings.append(Finding(severity='warn', category='nvme', message=f'NVMe temperature is {temperature:.1f}C'))
        if percentage_used is not None and percentage_used >= thresholds.nvme_percentage_used_warn:
            findings.append(Finding(severity='warn', category='nvme', message=f'NVMe percentage used is {percentage_used:.1f}%'))
        if media_errors is not None and media_errors >= thresholds.nvme_media_errors_fail:
            findings.append(Finding(severity='fail', category='nvme', message=f'NVMe media errors detected: {int(media_errors)}'))
        if error_entries is not None and error_entries >= thresholds.nvme_error_log_entries_warn:
            findings.append(Finding(severity='warn', category='nvme', message=f'NVMe error log entries detected: {int(error_entries)}'))

    return TestResult(
        name=f'nvme-collect:{target_device}',
        kind='collect',
        status=_derive_status(findings),
        details=details,
        findings=findings,
    )
