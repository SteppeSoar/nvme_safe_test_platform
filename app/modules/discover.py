from __future__ import annotations

import platform
import re
import shlex
import socket
from pathlib import Path

from app.core.executor import SafeExecutor
from app.core.models import Finding, TestResult


def _read_text(path: Path) -> str:
    try:
        return path.read_text(encoding='utf-8').strip()
    except OSError:
        return ''


def _extract_pci_address(path: Path) -> str:
    pattern = re.compile(r'^[0-9a-fA-F]{4}:[0-9a-fA-F]{2}:[0-9a-fA-F]{2}\.[0-7]$')
    for part in reversed(path.parts):
        if pattern.match(part):
            return part
    return ''


def _parse_lsblk_pairs(text: str) -> dict[str, dict[str, str]]:
    devices: dict[str, dict[str, str]] = {}
    for line in text.splitlines():
        if not line.strip():
            continue
        item: dict[str, str] = {}
        for token in shlex.split(line):
            key, _, value = token.partition('=')
            item[key.lower()] = value
        path = item.get('path')
        if path:
            devices[path] = item
    return devices


def discover_nvme_inventory(executor: SafeExecutor) -> TestResult:
    lsblk = executor.run('lsblk -P -o NAME,PATH,SIZE,TYPE,MOUNTPOINT,FSTYPE,MODEL')
    lsblk_map = _parse_lsblk_pairs(lsblk.stdout) if lsblk.returncode == 0 else {}
    sys_class = Path('/sys/class/nvme')
    findings: list[Finding] = []
    devices: list[dict[str, object]] = []

    if lsblk.returncode != 0:
        findings.append(Finding(severity='warn', category='discover', message='lsblk inventory collection failed'))
    if not sys_class.exists():
        findings.append(Finding(severity='warn', category='discover', message='/sys/class/nvme is not available'))
    else:
        for controller_dir in sorted(sys_class.glob('nvme[0-9]*')):
            if not controller_dir.is_dir():
                continue
            controller = f'/dev/{controller_dir.name}'
            device_symlink = controller_dir / 'device'
            pci_address = _extract_pci_address(device_symlink.resolve()) if device_symlink.exists() else ''
            model = _read_text(controller_dir / 'model')
            serial = _read_text(controller_dir / 'serial')
            firmware = _read_text(controller_dir / 'firmware_rev')
            namespaces: list[dict[str, str]] = []

            for namespace_dir in sorted(controller_dir.glob(f'{controller_dir.name}n*')):
                if not namespace_dir.is_dir():
                    continue
                namespace_path = f'/dev/{namespace_dir.name}'
                lsblk_item = lsblk_map.get(namespace_path, {})
                namespaces.append(
                    {
                        'name': namespace_dir.name,
                        'path': namespace_path,
                        'size': lsblk_item.get('size', ''),
                        'mountpoint': lsblk_item.get('mountpoint', ''),
                        'fstype': lsblk_item.get('fstype', ''),
                        'model': lsblk_item.get('model', '') or model,
                    }
                )

            devices.append(
                {
                    'controller': controller,
                    'pci_address': pci_address,
                    'model': model,
                    'serial': serial,
                    'firmware': firmware,
                    'namespaces': namespaces,
                }
            )

    if not devices:
        findings.append(Finding(severity='warn', category='discover', message='no NVMe controller found'))

    status = 'pass'
    if any(item.severity == 'warn' for item in findings):
        status = 'warn'
    return TestResult(
        name='nvme-inventory',
        kind='discover',
        status=status,
        details={
            'devices': devices,
            'lsblk_error': lsblk.stderr if lsblk.returncode != 0 else '',
        },
        findings=findings,
    )


def discover_environment(executor: SafeExecutor) -> TestResult:
    uname = executor.run('uname -a')
    inventory = discover_nvme_inventory(executor)
    status = 'pass' if uname.returncode == 0 and inventory.status == 'pass' else 'warn'
    findings = list(inventory.findings)
    if uname.returncode != 0:
        findings.append(Finding(severity='warn', category='discover', message='uname command failed'))
    return TestResult(
        name='environment-discovery',
        kind='discover',
        status=status,
        details={
            'hostname': socket.gethostname(),
            'platform': platform.platform(),
            'uname': uname.stdout or uname.stderr,
            'devices': inventory.details.get('devices', []),
        },
        findings=findings,
    )
