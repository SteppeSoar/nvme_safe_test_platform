from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from typing import Any


@dataclass
class CommandResult:
    command: list[str]
    returncode: int
    stdout: str
    stderr: str
    duration_seconds: float
    skipped: bool = False


@dataclass
class SafetyDecision:
    allowed: bool
    reason: str


@dataclass
class Finding:
    severity: str
    category: str
    message: str


@dataclass
class TestResult:
    name: str
    kind: str
    status: str
    details: dict[str, Any] = field(default_factory=dict)
    findings: list[Finding] = field(default_factory=list)


@dataclass
class RunSummary:
    mode: str
    generated_at: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
    hostname: str = 'unknown'
    platform: str = 'unknown'
    results: list[TestResult] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, payload: dict[str, Any]) -> 'RunSummary':
        results = []
        for item in payload.get('results', []):
            findings = [Finding(**finding) for finding in item.get('findings', [])]
            results.append(
                TestResult(
                    name=item['name'],
                    kind=item['kind'],
                    status=item['status'],
                    details=item.get('details', {}),
                    findings=findings,
                )
            )
        return cls(
            mode=payload.get('mode', 'report'),
            generated_at=payload.get('generated_at', datetime.now(timezone.utc).isoformat()),
            hostname=payload.get('hostname', 'unknown'),
            platform=payload.get('platform', 'unknown'),
            results=results,
        )
