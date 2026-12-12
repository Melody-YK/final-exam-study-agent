"""Sandboxed computation tests: one test per execution outcome."""

import pytest

from study_agent.modules.answering.computation import ComputationSandbox


@pytest.fixture
def sandbox(tmp_path):
    return ComputationSandbox(work_root=tmp_path, timeout_seconds=3)


@pytest.mark.asyncio
async def test_computation_returns_printed_values(sandbox: ComputationSandbox) -> None:
    result = await sandbox.run("print(10 * 512 + 128 * 128 * 512)")

    assert result.error == ""
    assert not result.timed_out
    assert result.stdout.strip() == str(10 * 512 + 128**2 * 512)


@pytest.mark.asyncio
async def test_computation_captures_syntax_errors(sandbox: ComputationSandbox) -> None:
    result = await sandbox.run("print(")

    assert result.stdout == ""
    assert "computation exited with code" in result.error
    assert not result.timed_out


@pytest.mark.asyncio
async def test_computation_respects_wall_clock_timeout(
    sandbox: ComputationSandbox,
) -> None:
    result = await sandbox.run(
        "total = 0\nfor n in range(10000):\n    for m in range(10000):\n        total += m"
    )

    assert result.timed_out
    assert result.stdout == ""


@pytest.mark.asyncio
async def test_computation_stops_runaway_loops(sandbox: ComputationSandbox) -> None:
    """Unbounded loop syntax is outside the mathematics language."""
    result = await sandbox.run("while True:\n    pass")

    assert result.stdout == ""
    assert "computation exited with code" in result.error
    assert not result.timed_out


@pytest.mark.asyncio
async def test_computation_flags_output_over_limit(sandbox: ComputationSandbox) -> None:
    result = await sandbox.run("print('x' * 100000)")

    assert result.output_truncated
    assert result.error == "computation output exceeded the limit"


@pytest.mark.asyncio
async def test_computation_rejects_empty_and_oversized_code(
    sandbox: ComputationSandbox,
) -> None:
    empty = await sandbox.run("   ")
    assert empty.error == "computation code is empty"

    oversized = await sandbox.run("x = 1\n" + "x += 1\n" * 5000)
    assert "length limit" in oversized.error


@pytest.mark.asyncio
async def test_computation_cannot_read_or_change_files_outside_its_directory(
    sandbox: ComputationSandbox,
    tmp_path,
) -> None:
    control = tmp_path / "control.txt"
    control.write_text("synthetic control", encoding="utf-8")

    result = await sandbox.run(
        f"from pathlib import Path\np = Path({str(control)!r})\n"
        "print(p.read_text())\np.write_text('changed')"
    )

    assert result.error
    assert "synthetic control" not in result.stdout
    assert control.read_text(encoding="utf-8") == "synthetic control"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "code",
    [
        "import socket\nprint(socket.gethostname())",
        "import subprocess\nsubprocess.run(['true'])",
        "__import__('os')",
        "open('untrusted-output.txt', 'w')",
        "eval('1 + 1')",
        "exec('print(1)')",
        "print((1).__class__.__mro__)",
        "print(print.__globals__)",
        "f = print\nf(1)",
        "print(1, file=1)",
        "import math\nprint(math.__dict__)",
        "print(2 ** 1000000000)",
        "print('x' * 1000000000)",
        "print(range(1000000000))",
    ],
)
async def test_computation_rejects_non_mathematical_capabilities(
    sandbox: ComputationSandbox,
    code: str,
) -> None:
    result = await sandbox.run(code)

    assert result.error
    assert result.stdout == ""


@pytest.mark.asyncio
async def test_computation_supports_multistep_mathematics(sandbox: ComputationSandbox) -> None:
    result = await sandbox.run(
        "total = 0\n"
        "for n in range(1, 5):\n"
        "    total += n * n\n"
        "if total == 30:\n"
        "    print('total', total, math.sqrt(total + 6), 1 << 8)"
    )

    assert result.error == ""
    assert result.stdout.strip() == "total 30 6.0 256"


@pytest.mark.asyncio
async def test_computation_bounds_expanded_nested_data(sandbox: ComputationSandbox) -> None:
    result = await sandbox.run("values = [0]\nfor n in range(100):\n    values = [values, values]")

    assert result.error
    assert result.stdout == ""


@pytest.mark.asyncio
async def test_computation_preserves_numeric_function_semantics(
    sandbox: ComputationSandbox,
) -> None:
    result = await sandbox.run("print(sum([1, 2], 10), round(2.2) << 1, min(3, 1), max([1, 4]))")

    assert result.error == ""
    assert result.stdout.strip() == "13 4 1 4"
