from __future__ import annotations

from pathlib import Path

from app.core.models import SafetyDecision


def _real_path(path: str | None) -> Path | None:
    if not path:
        return None
    return Path(path).expanduser().resolve()


def ensure_safe_test_path(path: str, safe_dirs: list[str]) -> SafetyDecision:
    target = _real_path(path)
    safe_roots = [_real_path(item) for item in safe_dirs]

    if target is None:
        return SafetyDecision(allowed=False, reason='empty target path')

    if target == Path('/'):
        return SafetyDecision(allowed=False, reason='root directory is forbidden')

    for root in safe_roots:
        if root and (target == root or root in target.parents):
            return SafetyDecision(allowed=True, reason=f'allowed under safe directory: {root}')
    return SafetyDecision(allowed=False, reason='path is outside safe_test_dirs whitelist')


def reject_block_device(path: str) -> SafetyDecision:
    target = Path(path)
    if str(target).startswith('/dev/'):
        return SafetyDecision(allowed=False, reason='device paths are forbidden for write tests')
    return SafetyDecision(allowed=True, reason='not a device path')
