from __future__ import annotations

import re


def parse_nvme_smart(text: str) -> dict[str, str]:
    result: dict[str, str] = {}
    for key in [
        'critical_warning',
        'temperature',
        'available_spare',
        'available_spare_threshold',
        'percentage_used',
        'data_units_read',
        'data_units_written',
        'media_errors',
        'num_err_log_entries',
        'power_cycles',
        'power_on_hours',
        'unsafe_shutdowns',
    ]:
        pattern = rf'{key}\s*:\s*(.+)'
        match = re.search(pattern, text, re.IGNORECASE)
        if match:
            result[key] = match.group(1).strip()
    return result


def parse_nvme_id_ctrl(text: str) -> dict[str, str]:
    result: dict[str, str] = {}
    mapping = {
        'vid': r'vid\s*:\s*(.+)',
        'ssvid': r'ssvid\s*:\s*(.+)',
        'sn': r'sn\s*:\s*(.+)',
        'mn': r'mn\s*:\s*(.+)',
        'fr': r'fr\s*:\s*(.+)',
    }
    for key, pattern in mapping.items():
        match = re.search(pattern, text, re.IGNORECASE)
        if match:
            result[key] = match.group(1).strip()
    return result
