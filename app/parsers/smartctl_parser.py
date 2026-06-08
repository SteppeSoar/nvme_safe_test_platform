from __future__ import annotations

import re


def parse_smartctl(text: str) -> dict[str, str]:
    result: dict[str, str] = {}
    patterns = {
        'model': r'Model Number:\s*(.+)',
        'serial': r'Serial Number:\s*(.+)',
        'firmware': r'Firmware Version:\s*(.+)',
        'critical_warning': r'Critical Warning:\s*(.+)',
        'temperature': r'Temperature:\s*(.+)',
        'available_spare': r'Available Spare:\s*(.+)',
        'percentage_used': r'Percentage Used:\s*(.+)',
        'unsafe_shutdowns': r'Unsafe Shutdowns:\s*(.+)',
        'media_errors': r'Media and Data Integrity Errors:\s*(.+)',
        'error_log_entries': r'Error Information Log Entries:\s*(.+)',
    }
    for key, pattern in patterns.items():
        match = re.search(pattern, text, re.IGNORECASE)
        if match:
            result[key] = match.group(1).strip()
    return result
