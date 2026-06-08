from __future__ import annotations

import json


def parse_fio_json(text: str) -> dict:
    payload = json.loads(text)
    jobs = payload.get('jobs', [])
    if not jobs:
        return {}
    job = jobs[0]
    metrics = {}
    for direction in ['read', 'write']:
        item = job.get(direction, {})
        if item:
            metrics[f'{direction}_iops'] = item.get('iops')
            metrics[f'{direction}_bw_bytes'] = item.get('bw_bytes')
            metrics[f'{direction}_lat_ns_mean'] = item.get('lat_ns', {}).get('mean')
    return metrics
