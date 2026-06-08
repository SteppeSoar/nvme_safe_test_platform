from __future__ import annotations

from app.core.executor import SafeExecutor
from app.core.models import Finding, TestResult
from app.parsers.lspci_parser import parse_lspci_verbose


def _derive_status(findings: list[Finding]) -> str:
    if any(item.severity == 'fail' for item in findings):
        return 'fail'
    if any(item.severity == 'warn' for item in findings):
        return 'warn'
    return 'pass'


def collect_pcie(
    executor: SafeExecutor,
    pcie_address: str,
    device_info: dict[str, object] | None = None,
) -> TestResult:
    result = executor.run(f'lspci -s {pcie_address} -vv')
    pcie_data = parse_lspci_verbose(result.stdout) if result.returncode == 0 else {'raw_error': result.stderr}
    details = {
        'pci_address': pcie_address,
        'device_info': device_info or {},
        'pcie': pcie_data,
    }
    findings: list[Finding] = []
    if result.returncode != 0:
        findings.append(Finding(severity='warn', category='pcie', message='lspci command failed or is unavailable'))
    else:
        current_speed = pcie_data.get('current_speed')
        max_speed = pcie_data.get('max_speed')
        current_width = pcie_data.get('current_width')
        max_width = pcie_data.get('max_width')
        if current_speed and max_speed and current_speed != max_speed:
            findings.append(Finding(severity='warn', category='pcie', message='PCIe link speed is lower than capability'))
        if current_width and max_width and current_width != max_width:
            findings.append(Finding(severity='warn', category='pcie', message='PCIe link width is lower than capability'))
        if pcie_data.get('correctable_errors'):
            findings.append(Finding(severity='warn', category='pcie', message=f"PCIe correctable errors detected: {pcie_data['correctable_errors']}"))
        if pcie_data.get('uncorrectable_errors'):
            findings.append(Finding(severity='fail', category='pcie', message=f"PCIe uncorrectable errors detected: {pcie_data['uncorrectable_errors']}"))
        if pcie_data.get('aer_present') == 'yes':
            findings.append(Finding(severity='info', category='pcie', message='AER capability block detected'))
    return TestResult(
        name=f'pcie-collect:{pcie_address}',
        kind='collect',
        status=_derive_status(findings),
        details=details,
        findings=findings,
    )
