from __future__ import annotations

import re

from app.core.config import ThresholdConfig
from app.core.executor import SafeExecutor
from app.core.models import Finding, TestResult
from app.parsers.smartctl_parser import parse_smartctl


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


def collect_smart(
    executor: SafeExecutor,
    target_device: str,
    thresholds: ThresholdConfig,
    device_info: dict[str, object] | None = None,
) -> TestResult:
    result = executor.run(f'smartctl -a {target_device}')
    smart_data = parse_smartctl(result.stdout) if result.returncode == 0 else {'raw_error': result.stderr}
    details = {
        'target_device': target_device,
        'device_info': device_info or {},
        'smartctl': smart_data,
    }
    findings: list[Finding] = []
    if result.returncode != 0:
        findings.append(Finding(severity='warn', category='smartctl', message='smartctl command failed or is unavailable'))
    else:
        critical_warning = _extract_number(smart_data.get('critical_warning'))
        temperature = _extract_number(smart_data.get('temperature'))
        percentage_used = _extract_number(smart_data.get('percentage_used'))
        media_errors = _extract_number(smart_data.get('media_errors'))
        error_entries = _extract_number(smart_data.get('error_log_entries'))

        if critical_warning and critical_warning > 0:
            findings.append(Finding(severity='fail', category='smartctl', message='SMART critical warning is non-zero'))
        if temperature is not None and temperature >= thresholds.smart_temperature_warn_c:
            findings.append(Finding(severity='warn', category='smartctl', message=f'SMART temperature is {temperature:.1f}C'))
        if percentage_used is not None and percentage_used >= thresholds.smart_percentage_used_warn:
            findings.append(Finding(severity='warn', category='smartctl', message=f'SMART percentage used is {percentage_used:.1f}%'))
        if media_errors is not None and media_errors >= thresholds.smart_media_errors_fail:
            findings.append(Finding(severity='fail', category='smartctl', message=f'SMART media errors detected: {int(media_errors)}'))
        if error_entries is not None and error_entries >= thresholds.smart_error_log_entries_warn:
            findings.append(Finding(severity='warn', category='smartctl', message=f'SMART error log entries detected: {int(error_entries)}'))

    return TestResult(
        name=f'smart-collect:{target_device}',
        kind='collect',
        status=_derive_status(findings),
        details=details,
        findings=findings,
    )
