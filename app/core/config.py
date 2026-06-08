from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

@dataclass
class PlatformConfig:
    safe_test_dirs: list[str] = field(default_factory=lambda: ['/var/tmp/nvme-safe-test'])
    command_timeout_seconds: int = 30
    fio_timeout_seconds: int = 600
    max_test_file_size_mb: int = 4096
    command_whitelist: list[str] = field(
        default_factory=lambda: ['nvme', 'smartctl', 'lspci', 'lsblk', 'fio', 'uname']
    )
    blocked_substrings: list[str] = field(
        default_factory=lambda: ['format', 'sanitize', 'fw-download', 'fw-commit', 'mkfs', 'dd ']
    )


@dataclass
class ThresholdConfig:
    iops_drop_pct_warn: float = 10.0
    iops_drop_pct_fail: float = 20.0
    bandwidth_drop_pct_warn: float = 10.0
    bandwidth_drop_pct_fail: float = 20.0
    latency_increase_pct_warn: float = 15.0
    latency_increase_pct_fail: float = 30.0
    nvme_temperature_warn_c: float = 70.0
    nvme_percentage_used_warn: float = 80.0
    nvme_media_errors_fail: int = 1
    nvme_error_log_entries_warn: int = 1
    smart_temperature_warn_c: float = 70.0
    smart_percentage_used_warn: float = 80.0
    smart_media_errors_fail: int = 1
    smart_error_log_entries_warn: int = 1


@dataclass
class CaseConfig:
    name: str
    type: str
    auto_discover: bool = False
    scenario_name: str | None = None
    scenarios: list[dict[str, Any]] = field(default_factory=list)
    target_device: str | None = None
    target_mountpoint: str | None = None
    target_file: str | None = None
    commands: list[str] = field(default_factory=list)
    fio: dict[str, Any] = field(default_factory=dict)
    compare_with: str | None = None


def _parse_scalar(raw_value: str) -> Any:
    value = raw_value.strip()
    if not value:
        return ''
    if value.startswith(("'", '"')) and value.endswith(("'", '"')):
        return value[1:-1]
    lowered = value.lower()
    if lowered == 'true':
        return True
    if lowered == 'false':
        return False
    try:
        if '.' in value:
            return float(value)
        return int(value)
    except ValueError:
        return value


def _parse_key_value(text: str) -> tuple[str, str | None]:
    key, _, remainder = text.partition(':')
    remainder = remainder.strip()
    return key.strip(), remainder or None


def _parse_block(lines: list[tuple[int, str]], start: int, indent: int) -> tuple[Any, int]:
    is_list = lines[start][1] == '-' or lines[start][1].startswith('- ')
    if is_list:
        items = []
        index = start
        while index < len(lines):
            current_indent, text = lines[index]
            if current_indent != indent or not (text == '-' or text.startswith('- ')):
                break
            item_text = '' if text == '-' else text[2:].strip()
            if item_text:
                items.append(_parse_scalar(item_text))
                index += 1
                continue
            child_indent = lines[index + 1][0]
            item, index = _parse_block(lines, index + 1, child_indent)
            items.append(item)
        return items, index

    mapping: dict[str, Any] = {}
    index = start
    while index < len(lines):
        current_indent, text = lines[index]
        if current_indent != indent or text.startswith('- '):
            break
        key, remainder = _parse_key_value(text)
        if remainder is not None:
            mapping[key] = _parse_scalar(remainder)
            index += 1
            continue
        if index + 1 >= len(lines) or lines[index + 1][0] <= current_indent:
            mapping[key] = {}
            index += 1
            continue
        child_indent = lines[index + 1][0]
        child, index = _parse_block(lines, index + 1, child_indent)
        mapping[key] = child
    return mapping, index


def load_yaml(path: str | Path) -> dict[str, Any]:
    parsed_lines: list[tuple[int, str]] = []
    for raw_line in Path(path).read_text(encoding='utf-8').splitlines():
        stripped = raw_line.strip()
        if not stripped or stripped.startswith('#'):
            continue
        indent = len(raw_line) - len(raw_line.lstrip(' '))
        parsed_lines.append((indent, stripped))
    if not parsed_lines:
        return {}
    data, _ = _parse_block(parsed_lines, 0, parsed_lines[0][0])
    return data if isinstance(data, dict) else {}


def load_platform_config(path: str | Path) -> PlatformConfig:
    return PlatformConfig(**load_yaml(path))


def load_threshold_config(path: str | Path) -> ThresholdConfig:
    return ThresholdConfig(**load_yaml(path))


def load_case_config(path: str | Path) -> CaseConfig:
    return CaseConfig(**load_yaml(path))
