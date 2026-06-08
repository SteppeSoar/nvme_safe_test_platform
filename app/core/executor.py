from __future__ import annotations

import shlex
import subprocess
import time
from pathlib import Path

from app.core.config import PlatformConfig
from app.core.models import CommandResult


class SafeExecutor:
    def __init__(self, config: PlatformConfig):
        self.config = config

    def validate_command(self, command: str) -> None:
        parts = shlex.split(command)
        if not parts:
            raise ValueError('empty command')

        binary = Path(parts[0]).name
        if binary not in self.config.command_whitelist:
            raise ValueError(f'command not allowed: {binary}')

        lowered_parts = [part.lower() for part in parts[1:]]
        for token in self.config.blocked_substrings:
            normalized = token.strip().lower()
            if any(part == normalized for part in lowered_parts):
                raise ValueError(f'blocked command fragment detected: {token}')

    def run(self, command: str, timeout: int | None = None, dry_run: bool = False) -> CommandResult:
        self.validate_command(command)
        parsed = shlex.split(command)
        if dry_run:
            return CommandResult(
                command=parsed,
                returncode=0,
                stdout='DRY-RUN: command not executed',
                stderr='',
                duration_seconds=0.0,
                skipped=True,
            )

        start = time.perf_counter()
        try:
            completed = subprocess.run(
                parsed,
                capture_output=True,
                text=True,
                timeout=timeout or self.config.command_timeout_seconds,
                check=False,
            )
        except FileNotFoundError:
            return CommandResult(
                command=parsed,
                returncode=127,
                stdout='',
                stderr=f'command not found: {parsed[0]}',
                duration_seconds=round(time.perf_counter() - start, 3),
            )
        except subprocess.TimeoutExpired:
            return CommandResult(
                command=parsed,
                returncode=124,
                stdout='',
                stderr='command execution timed out',
                duration_seconds=round(time.perf_counter() - start, 3),
            )
        return CommandResult(
            command=parsed,
            returncode=completed.returncode,
            stdout=completed.stdout,
            stderr=completed.stderr,
            duration_seconds=round(time.perf_counter() - start, 3),
        )
