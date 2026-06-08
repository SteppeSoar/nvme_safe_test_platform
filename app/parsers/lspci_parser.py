from __future__ import annotations

import re


def parse_lspci_verbose(text: str) -> dict[str, str]:
    result: dict[str, str] = {}
    speed_match = re.search(r'LnkSta:\s+Speed\s+([0-9.]+GT/s).*Width\s+x(\d+)', text)
    cap_match = re.search(r'LnkCap:\s+Port #\d+,\s+Speed\s+([0-9.]+GT/s).*Width\s+x(\d+)', text)
    aer_match = re.search(r'AER', text)
    ce_match = re.search(r'CESta:\s*(.+)', text)
    ue_match = re.search(r'UESta:\s*(.+)', text)

    if speed_match:
        result['current_speed'] = speed_match.group(1)
        result['current_width'] = speed_match.group(2)
    if cap_match:
        result['max_speed'] = cap_match.group(1)
        result['max_width'] = cap_match.group(2)
    result['aer_present'] = 'yes' if aer_match else 'no'
    if ce_match:
        result['correctable_errors'] = ', '.join(re.findall(r'([A-Za-z0-9]+)\+', ce_match.group(1)))
    if ue_match:
        result['uncorrectable_errors'] = ', '.join(re.findall(r'([A-Za-z0-9]+)\+', ue_match.group(1)))
    return result
