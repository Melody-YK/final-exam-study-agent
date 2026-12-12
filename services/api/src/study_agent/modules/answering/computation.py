"""Run model calculations through a trusted mathematics interpreter.

The model's source is data for a hand-written AST interpreter, never executable
Python. Process resource limits bound that interpreter; they are not an OS sandbox.
"""

from __future__ import annotations

import sys
from dataclasses import dataclass
from pathlib import Path

from study_worker.sandbox import (
    CommandPolicy,
    ProcessBoundaryError,
    ProcessResourceLimits,
    ProcessTimeoutError,
    RestrictedProcessRunner,
    SandboxManager,
)

DEFAULT_COMPUTATION_TIMEOUT_SECONDS = 30.0
MAX_COMPUTATION_CODE_CHARS = 8_000
MAX_COMPUTATION_OUTPUT_CHARS = 4_000
_DEFAULT_WORK_ROOT = Path(".local/computation-sandbox")
_CALCULATOR = Path(__file__).with_name("calculator.py").resolve()


@dataclass(frozen=True, slots=True)
class ComputationResult:
    """Normalized outcome of one sandboxed computation attempt."""

    stdout: str
    error: str
    timed_out: bool
    output_truncated: bool

    def summary(self) -> dict[str, str]:
        """Compact serialization for prompt injection."""
        fields = {"stdout": self.stdout[:2_000], "error": self.error[:500]}
        if self.timed_out:
            fields["timed_out"] = "true"
        if self.output_truncated:
            fields["output_truncated"] = "true"
        return fields


def _validate_script_argv(argv: tuple[str, ...]) -> bool:
    return argv == ("-I", "-S", str(_CALCULATOR), "calculation.txt")


class ComputationSandbox:
    """Evaluate the supported mathematics language in a bounded child process."""

    def __init__(
        self,
        *,
        work_root: Path = _DEFAULT_WORK_ROOT,
        timeout_seconds: float = DEFAULT_COMPUTATION_TIMEOUT_SECONDS,
    ) -> None:
        # The venv interpreter is usually a symlink; the sandbox requires a
        # regular file, so resolve it to the real interpreter first.
        executable = Path(sys.executable).resolve()
        self._runner = RestrictedProcessRunner(
            (
                CommandPolicy(
                    name="sandbox-python",
                    executable=executable,
                    validate_args=_validate_script_argv,
                ),
            ),
            max_output_bytes=64 * 1024,
            resource_limits=ProcessResourceLimits(cpu_seconds=20),
        )
        self._manager = SandboxManager(work_root)
        self._timeout_seconds = timeout_seconds

    async def run(self, code: str) -> ComputationResult:
        code = code.strip()
        if not code:
            return ComputationResult(
                stdout="",
                error="computation code is empty",
                timed_out=False,
                output_truncated=False,
            )
        if len(code) > MAX_COMPUTATION_CODE_CHARS:
            return ComputationResult(
                stdout="",
                error="computation code exceeds the length limit",
                timed_out=False,
                output_truncated=False,
            )
        with self._manager.create() as sandbox:
            script = sandbox.root / "calculation.txt"
            script.write_text(code, encoding="utf-8")
            try:
                result = await self._runner.run(
                    "sandbox-python",
                    ("-I", "-S", str(_CALCULATOR), script.name),
                    sandbox=sandbox,
                    timeout_seconds=self._timeout_seconds,
                )
            except ProcessTimeoutError:
                return ComputationResult(
                    stdout="",
                    error="computation timed out",
                    timed_out=True,
                    output_truncated=False,
                )
            except ProcessBoundaryError as exc:
                if exc.code == "PROCESS_OUTPUT_LIMIT":
                    return ComputationResult(
                        stdout="",
                        error="computation output exceeded the limit",
                        timed_out=False,
                        output_truncated=True,
                    )
                return ComputationResult(
                    stdout="",
                    error=f"computation rejected: {exc.code}",
                    timed_out=False,
                    output_truncated=False,
                )
        stdout = result.stdout.decode("utf-8", errors="replace")[:MAX_COMPUTATION_OUTPUT_CHARS]
        if result.returncode != 0:
            stderr = result.stderr.decode("utf-8", errors="replace")[:800]
            return ComputationResult(
                stdout=stdout,
                error=f"computation exited with code {result.returncode}: {stderr}",
                timed_out=False,
                output_truncated=False,
            )
        return ComputationResult(stdout=stdout, error="", timed_out=False, output_truncated=False)
