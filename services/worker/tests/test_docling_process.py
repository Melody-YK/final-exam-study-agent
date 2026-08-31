"""Deterministic coverage for the isolated Docling subprocess adapter.

These tests never execute the Docling runtime: a fake runner replaces
``RestrictedProcessRunner`` inside the parser module so every process
boundary, child error, and result-validation branch is exercised against
temporary files only.
"""

from __future__ import annotations

import json
from collections.abc import Awaitable, Callable
from pathlib import Path

import pytest

from study_worker.parsers import docling_process
from study_worker.parsers.docling_process import DoclingBackend, DoclingSubprocessParser
from study_worker.parsers.normalize import RawDocument
from study_worker.parsers.protocols import ParseRequest, ParserExecutionError
from study_worker.sandbox import (
    ProcessBoundaryError,
    ProcessResult,
    ProcessTimeoutError,
    Sandbox,
)

_DIGEST = "a" * 64
_OTHER_DIGEST = "b" * 64


class _FakeRunner:
    """Replacement for ``RestrictedProcessRunner`` that never spawns a process."""

    def __init__(
        self,
        policies: object = (),
        *,
        max_output_bytes: int = 4096,
        environment: object = None,
        resource_limits: object = None,
    ) -> None:
        del max_output_bytes, environment, resource_limits
        self.policies = tuple(policies)  # type: ignore[arg-type]
        self.calls: list[tuple[str, tuple[str, ...], Sandbox, float]] = []
        self.handler: (
            Callable[[str, tuple[str, ...], Sandbox, float], Awaitable[ProcessResult]] | None
        ) = None

    async def run(
        self,
        command_name: str,
        args: tuple[str, ...],
        *,
        sandbox: Sandbox,
        timeout_seconds: float,
    ) -> ProcessResult:
        self.calls.append((command_name, args, sandbox, timeout_seconds))
        if self.handler is None:
            raise AssertionError("fake runner handler not configured")
        return await self.handler(command_name, args, sandbox, timeout_seconds)


def _executable_file(tmp_path: Path, name: str = "docling-run") -> Path:
    executable = tmp_path / name
    executable.write_text("#!/bin/sh\n", encoding="utf-8")
    executable.chmod(0o700)
    return executable


def _artifacts_dir(tmp_path: Path) -> Path:
    artifacts = tmp_path / "artifacts"
    artifacts.mkdir()
    return artifacts


def _sandbox(tmp_path: Path) -> Sandbox:
    root = tmp_path / "sandbox"
    root.mkdir()
    output_dir = root / "output"
    output_dir.mkdir()
    return Sandbox(root=root, input_path=root / "input.bin", output_dir=output_dir)


def _request(
    sandbox: Sandbox,
    digest: str = _DIGEST,
    *,
    pages: tuple[int, ...] = (1,),
    media_type: str = "application/pdf",
) -> ParseRequest:
    return ParseRequest(
        job_id="job-docling",
        document_id="document-1",
        document_sha256=digest,
        media_type=media_type,
        input_path=sandbox.input_path,
        output_dir=sandbox.output_dir,
        requested_pages=pages,
    )


def _make_parser(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    *,
    backend: DoclingBackend = "standard",
    max_pages: int = 10,
    max_result_bytes: int = 1_000_000,
) -> tuple[DoclingSubprocessParser, _FakeRunner]:
    runner = _FakeRunner()

    def restricted_runner_factory(
        policies: object,
        **kwargs: object,
    ) -> _FakeRunner:
        runner.policies = tuple(policies)  # type: ignore[arg-type]
        runner.max_output_bytes = kwargs.get("max_output_bytes")
        return runner

    monkeypatch.setattr(docling_process, "RestrictedProcessRunner", restricted_runner_factory)
    parser = DoclingSubprocessParser(
        executable=_executable_file(tmp_path),
        artifacts_root=_artifacts_dir(tmp_path),
        backend=backend,
        max_pages=max_pages,
        max_result_bytes=max_result_bytes,
    )
    return parser, runner


def _document_payload(
    digest: str = _DIGEST,
    *,
    backend: str = "standard",
    pages: tuple[int, ...] = (1,),
    total_page_count: int = 1,
    parser_profile: str = "native-v1",
) -> dict[str, object]:
    return {
        "schema_version": "1.0",
        "document_sha256": digest,
        "parser_profile": parser_profile,
        "source_backend": f"docling-{backend}",
        "source_version": "2.117.0",
        "total_page_count": total_page_count,
        "pages": [
            {
                "ordinal": ordinal,
                "width": 1000,
                "height": 1000,
                "source_kind": "page",
                "native_text_present": True,
                "blocks": [
                    {
                        "type": "paragraph",
                        "text": f"page {ordinal}",
                        "bbox": {"x0": 10, "top": 20, "x1": 900, "bottom": 120},
                        "reading_order": 0,
                        "confidence": 0.99,
                        "section_path": [],
                        "metadata": {},
                    }
                ],
                "metadata": {},
            }
            for ordinal in pages
        ],
    }


def _write_output(sandbox: Sandbox, parser: DoclingSubprocessParser, payload: object) -> Path:
    output_path = sandbox.root / parser._output_path
    output_path.parent.mkdir(parents=True, exist_ok=True)
    if isinstance(payload, bytes):
        output_path.write_bytes(payload)
    else:
        output_path.write_text(json.dumps(payload), encoding="utf-8")
    return output_path


def _ok_handler(
    *,
    returncode: int = 0,
    stdout: bytes = b"",
) -> Callable[[str, tuple[str, ...], Sandbox, float], Awaitable[ProcessResult]]:
    async def handler(
        _command_name: str,
        _args: tuple[str, ...],
        _sandbox: Sandbox,
        _timeout_seconds: float,
    ) -> ProcessResult:
        return ProcessResult(returncode=returncode, stdout=stdout, stderr=b"")

    return handler


def _document_handler(
    parser: DoclingSubprocessParser,
    sandbox: Sandbox,
    payload: object,
) -> Callable[[str, tuple[str, ...], Sandbox, float], Awaitable[ProcessResult]]:
    async def handler(
        _command_name: str,
        _args: tuple[str, ...],
        _sandbox: Sandbox,
        _timeout_seconds: float,
    ) -> ProcessResult:
        _write_output(_sandbox, parser, payload)
        return ProcessResult(returncode=0, stdout=b"", stderr=b"")

    return handler


# ---------------------------------------------------------------------------
# Constructor and argument policy
# ---------------------------------------------------------------------------


def test_constructor_rejects_non_positive_limits(tmp_path: Path) -> None:
    executable = _executable_file(tmp_path)
    artifacts = _artifacts_dir(tmp_path)
    with pytest.raises(ValueError, match="must be positive"):
        DoclingSubprocessParser(
            executable=executable,
            artifacts_root=artifacts,
            backend="standard",
            max_pages=0,
            max_result_bytes=1024,
        )
    with pytest.raises(ValueError, match="must be positive"):
        DoclingSubprocessParser(
            executable=executable,
            artifacts_root=artifacts,
            backend="standard",
            max_pages=10,
            max_result_bytes=0,
        )


def test_constructor_rejects_unusable_executable(tmp_path: Path) -> None:
    artifacts = _artifacts_dir(tmp_path)
    target = _executable_file(tmp_path, name="real-docling")
    relative = Path("relative-docling")
    missing = tmp_path / "missing-docling"
    non_executable = tmp_path / "non-executable"
    non_executable.write_text("#!/bin/sh\n", encoding="utf-8")
    non_executable.chmod(0o644)
    symlink = tmp_path / "docling-link"
    symlink.symlink_to(target)
    for bad in (relative, missing, non_executable, symlink):
        with pytest.raises(ValueError, match="executable is unavailable"):
            DoclingSubprocessParser(
                executable=bad,
                artifacts_root=artifacts,
                backend="standard",
                max_pages=10,
                max_result_bytes=1024,
            )


def test_constructor_rejects_unusable_artifacts_root(tmp_path: Path) -> None:
    executable = _executable_file(tmp_path)
    relative = Path("relative-artifacts")
    missing = tmp_path / "missing-artifacts"
    file_root = tmp_path / "artifact-file"
    file_root.write_text("not a directory", encoding="utf-8")
    symlink = tmp_path / "artifacts-link"
    symlink.symlink_to(missing)
    for bad in (relative, missing, file_root, symlink):
        with pytest.raises(ValueError, match="artifacts root is unavailable"):
            DoclingSubprocessParser(
                executable=executable,
                artifacts_root=bad,
                backend="standard",
                max_pages=10,
                max_result_bytes=1024,
            )


def test_constructor_accepts_valid_paths_and_records_policy(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    parser, runner = _make_parser(
        tmp_path,
        monkeypatch,
        backend="vlm",
        max_pages=30,
        max_result_bytes=2048,
    )

    assert parser._backend == "vlm"
    assert parser._max_pages == 30
    assert parser._max_result_bytes == 2048
    assert parser._output_path == Path("output/docling-vlm.json")
    assert len(runner.policies) == 1
    policy = runner.policies[0]
    assert policy.name == "docling-vlm"
    assert policy.executable == parser._executable
    assert policy.validate_args(parser._args(_request(_sandbox(tmp_path)))) is True


def test_args_builds_the_expected_invocation(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    parser, _ = _make_parser(tmp_path, monkeypatch, backend="vlm", max_pages=25)
    request = _request(_sandbox(tmp_path), pages=(7,))

    assert parser._args(request) == (
        "run",
        "--backend",
        "vlm",
        "--input",
        "input.bin",
        "--document-sha256",
        _DIGEST,
        "--page",
        "7",
        "--artifacts-root",
        str(parser._artifacts_root),
        "--max-pages",
        "25",
        "--output",
        "output/docling-vlm.json",
    )


def _mutations(
    parser: DoclingSubprocessParser,
    request: ParseRequest,
) -> dict[str, tuple[str, ...]]:
    args = parser._args(request)

    def replace(index: int, value: str) -> tuple[str, ...]:
        return (*args[:index], value, *args[index + 1 :])

    return {
        "extra_argument": (*args, "--extra"),
        "missing_argument": args[:14],
        "wrong_backend": replace(2, "other"),
        "wrong_input_name": replace(4, "other.bin"),
        "missing_sha_flag": replace(5, "--document-id"),
        "non_hex_sha": replace(6, "xyz"),
        "short_sha": replace(6, "b" * 63),
        "non_integer_page": replace(8, "one"),
        "zero_page": replace(8, "0"),
        "negative_page": replace(8, "-1"),
        "wrong_page_flag": replace(7, "--pages"),
        "wrong_artifacts_root": replace(10, "/other/artifacts"),
        "wrong_max_pages": replace(12, "99"),
        "wrong_output": replace(14, "other.json"),
    }


def test_validate_args_accepts_only_the_canonical_invocation(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    parser, runner = _make_parser(tmp_path, monkeypatch)
    request = _request(_sandbox(tmp_path), pages=(3,))
    canonical = parser._args(request)

    assert parser._validate_args(canonical) is True
    assert runner.policies[0].validate_args(canonical) is True
    for name, mutated in _mutations(parser, request).items():
        assert parser._validate_args(mutated) is False, name
        assert runner.policies[0].validate_args(mutated) is False, name


# ---------------------------------------------------------------------------
# Child error payload normalization
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("payload", "expected"),
    (
        (b"", ("DOCLING_CHILD_FAILED", True)),
        (b"not-json", ("DOCLING_CHILD_FAILED", True)),
        (b"[1, 2]", ("DOCLING_CHILD_FAILED", True)),
        (b'{"retryable": true}', ("DOCLING_CHILD_FAILED", True)),
        (b'{"code": "lowercase"}', ("DOCLING_CHILD_FAILED", True)),
        (b'{"code": "A_B", "retryable": true}', ("A_B", True)),
        (b'{"code": "A_B", "retryable": "yes"}', ("A_B", False)),
        (b'{"code": "A_B", "retryable": null}', ("A_B", False)),
    ),
)
def test_parse_child_error_normalizes_payloads(
    payload: bytes,
    expected: tuple[str, bool],
) -> None:
    assert docling_process._parse_child_error(payload) == expected


# ---------------------------------------------------------------------------
# parse() failure mapping
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_parse_rejects_sandbox_mismatch(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    parser, runner = _make_parser(tmp_path, monkeypatch)
    sandbox = _sandbox(tmp_path)
    foreign_root = tmp_path / "foreign"
    foreign_root.mkdir()
    request = _request(
        Sandbox(
            root=foreign_root,
            input_path=foreign_root / "input.bin",
            output_dir=foreign_root / "output",
        )
    )

    with pytest.raises(ParserExecutionError) as caught:
        await parser.parse(request, sandbox=sandbox, timeout_seconds=5)

    assert caught.value.code == "DOCLING_SANDBOX_MISMATCH"
    assert runner.calls == []


@pytest.mark.asyncio
async def test_parse_rejects_non_pdf_media_type(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    parser, runner = _make_parser(tmp_path, monkeypatch)
    sandbox = _sandbox(tmp_path)
    request = _request(sandbox, media_type="text/markdown")

    with pytest.raises(ParserExecutionError) as caught:
        await parser.parse(request, sandbox=sandbox, timeout_seconds=5)

    assert caught.value.code == "UNSUPPORTED_MEDIA_TYPE"
    assert runner.calls == []


@pytest.mark.asyncio
async def test_parse_rejects_invalid_page_requests(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    parser, runner = _make_parser(tmp_path, monkeypatch)
    sandbox = _sandbox(tmp_path)

    for pages in ((), (1, 2)):
        request = _request(sandbox, pages=pages)
        with pytest.raises(ParserExecutionError) as caught:
            await parser.parse(request, sandbox=sandbox, timeout_seconds=5)
        assert caught.value.code == "DOCLING_PAGE_REQUEST_INVALID"
    assert runner.calls == []


@pytest.mark.asyncio
async def test_parse_maps_timeout_and_boundary_failures_to_retryable_errors(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    parser, runner = _make_parser(tmp_path, monkeypatch)
    sandbox = _sandbox(tmp_path)
    request = _request(sandbox)

    async def timeout_handler(
        _command_name: str,
        _args: tuple[str, ...],
        _sandbox: Sandbox,
        _timeout_seconds: float,
    ) -> ProcessResult:
        raise ProcessTimeoutError()

    runner.handler = timeout_handler
    with pytest.raises(ParserExecutionError) as caught:
        await parser.parse(request, sandbox=sandbox, timeout_seconds=5)
    assert caught.value.code == "DOCLING_TIMEOUT"
    assert caught.value.retryable is True

    async def boundary_handler(
        _command_name: str,
        _args: tuple[str, ...],
        _sandbox: Sandbox,
        _timeout_seconds: float,
    ) -> ProcessResult:
        raise ProcessBoundaryError("ARGV_NOT_ALLOWED")

    runner.handler = boundary_handler
    with pytest.raises(ParserExecutionError) as caught:
        await parser.parse(request, sandbox=sandbox, timeout_seconds=5)
    assert caught.value.code == "DOCLING_CHILD_FAILED"
    assert caught.value.retryable is True

    assert [call[0] for call in runner.calls] == ["docling-standard", "docling-standard"]
    assert [call[1] for call in runner.calls] == [parser._args(request), parser._args(request)]
    assert [call[3] for call in runner.calls] == [5, 5]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("stdout", "expected_code", "expected_retryable"),
    (
        (
            b'{"code": "DOCLING_INPUT_UNREADABLE", "retryable": true}',
            "DOCLING_INPUT_UNREADABLE",
            True,
        ),
        (
            b'{"code": "DOCLING_INPUT_UNREADABLE", "retryable": false}',
            "DOCLING_INPUT_UNREADABLE",
            False,
        ),
        (b"", "DOCLING_CHILD_FAILED", True),
        (b"garbage", "DOCLING_CHILD_FAILED", True),
    ),
)
async def test_parse_maps_nonzero_child_exit_to_child_error(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    stdout: bytes,
    expected_code: str,
    expected_retryable: bool,
) -> None:
    parser, runner = _make_parser(tmp_path, monkeypatch)
    sandbox = _sandbox(tmp_path)
    runner.handler = _ok_handler(returncode=7, stdout=stdout)

    with pytest.raises(ParserExecutionError) as caught:
        await parser.parse(_request(sandbox), sandbox=sandbox, timeout_seconds=5)

    assert caught.value.code == expected_code
    assert caught.value.retryable is expected_retryable


@pytest.mark.asyncio
async def test_parse_rejects_missing_output(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    parser, runner = _make_parser(tmp_path, monkeypatch)
    sandbox = _sandbox(tmp_path)
    runner.handler = _ok_handler()

    with pytest.raises(ParserExecutionError) as caught:
        await parser.parse(_request(sandbox), sandbox=sandbox, timeout_seconds=5)

    assert caught.value.code == "DOCLING_RESULT_INVALID"


@pytest.mark.asyncio
async def test_parse_rejects_symlinked_output(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    parser, runner = _make_parser(tmp_path, monkeypatch)
    sandbox = _sandbox(tmp_path)
    target = tmp_path / "elsewhere.json"
    target.write_text(json.dumps(_document_payload()), encoding="utf-8")

    async def symlink_handler(
        _command_name: str,
        _args: tuple[str, ...],
        sandbox: Sandbox,
        _timeout_seconds: float,
    ) -> ProcessResult:
        output_path = sandbox.root / parser._output_path
        output_path.parent.mkdir(parents=True, exist_ok=True)
        output_path.symlink_to(target)
        return ProcessResult(returncode=0, stdout=b"", stderr=b"")

    runner.handler = symlink_handler
    with pytest.raises(ParserExecutionError) as caught:
        await parser.parse(_request(sandbox), sandbox=sandbox, timeout_seconds=5)

    assert caught.value.code == "DOCLING_RESULT_INVALID"


@pytest.mark.asyncio
async def test_parse_rejects_oversized_output(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    parser, runner = _make_parser(tmp_path, monkeypatch, max_result_bytes=1024)
    sandbox = _sandbox(tmp_path)
    payload = json.dumps(_document_payload()).encode() + b"x" * 4096
    runner.handler = _document_handler(parser, sandbox, payload)

    with pytest.raises(ParserExecutionError) as caught:
        await parser.parse(_request(sandbox), sandbox=sandbox, timeout_seconds=5)

    assert caught.value.code == "DOCLING_RESULT_TOO_LARGE"


@pytest.mark.asyncio
async def test_parse_rejects_invalid_json_output(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    parser, runner = _make_parser(tmp_path, monkeypatch)
    sandbox = _sandbox(tmp_path)
    runner.handler = _document_handler(parser, sandbox, b"not-json{")

    with pytest.raises(ParserExecutionError) as caught:
        await parser.parse(_request(sandbox), sandbox=sandbox, timeout_seconds=5)

    assert caught.value.code == "DOCLING_RESULT_INVALID"


@pytest.mark.asyncio
async def test_parse_rejects_model_validation_failure(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    parser, runner = _make_parser(tmp_path, monkeypatch)
    sandbox = _sandbox(tmp_path)
    payload = _document_payload()
    payload["total_page_count"] = 0
    runner.handler = _document_handler(parser, sandbox, payload)

    with pytest.raises(ParserExecutionError) as caught:
        await parser.parse(_request(sandbox), sandbox=sandbox, timeout_seconds=5)

    assert caught.value.code == "DOCLING_RESULT_INVALID"


@pytest.mark.asyncio
async def test_parse_rejects_hash_mismatch(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    parser, runner = _make_parser(tmp_path, monkeypatch)
    sandbox = _sandbox(tmp_path)
    runner.handler = _document_handler(parser, sandbox, _document_payload(_OTHER_DIGEST))

    with pytest.raises(ParserExecutionError) as caught:
        await parser.parse(_request(sandbox), sandbox=sandbox, timeout_seconds=5)

    assert caught.value.code == "DOCLING_RESULT_HASH_MISMATCH"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "payload",
    (
        _document_payload(parser_profile="ocr-v1"),
        _document_payload(backend="vlm"),
    ),
)
async def test_parse_rejects_backend_mismatch(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    payload: dict[str, object],
) -> None:
    parser, runner = _make_parser(tmp_path, monkeypatch, backend="standard")
    sandbox = _sandbox(tmp_path)
    runner.handler = _document_handler(parser, sandbox, payload)

    with pytest.raises(ParserExecutionError) as caught:
        await parser.parse(_request(sandbox), sandbox=sandbox, timeout_seconds=5)

    assert caught.value.code == "DOCLING_RESULT_BACKEND_MISMATCH"


@pytest.mark.asyncio
async def test_parse_rejects_coverage_mismatch(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    parser, runner = _make_parser(tmp_path, monkeypatch)
    sandbox = _sandbox(tmp_path)
    payload = _document_payload(pages=(2,), total_page_count=2)
    runner.handler = _document_handler(parser, sandbox, payload)

    with pytest.raises(ParserExecutionError) as caught:
        await parser.parse(_request(sandbox, pages=(1,)), sandbox=sandbox, timeout_seconds=5)

    assert caught.value.code == "DOCLING_RESULT_COVERAGE_MISMATCH"


@pytest.mark.asyncio
async def test_parse_returns_valid_normalized_document(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    parser, runner = _make_parser(tmp_path, monkeypatch, backend="standard")
    sandbox = _sandbox(tmp_path)
    request = _request(sandbox, pages=(1,))
    runner.handler = _document_handler(parser, sandbox, _document_payload())

    result = await parser.parse(request, sandbox=sandbox, timeout_seconds=5)

    assert isinstance(result, RawDocument)
    assert result.document_sha256 == _DIGEST
    assert result.parser_profile == "native-v1"
    assert result.source_backend == "docling-standard"
    assert [page.ordinal for page in result.pages] == [1]
    assert result.pages[0].blocks[0].text == "page 1"
    assert result.pages[0].blocks[0].reading_order == 0
    assert runner.calls == [("docling-standard", parser._args(request), sandbox, 5)]
