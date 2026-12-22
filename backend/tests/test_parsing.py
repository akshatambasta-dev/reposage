"""Tests for Tree-sitter Python/TS/JS parsing and AST-aware code chunking."""

from __future__ import annotations

from app.parsing import chunk_file, make_chunk_id, parse_source_file


def test_parse_python_symbols_routes_calls_and_nested_defs() -> None:
    code = '''from app.auth import verify_api_token

@app.post("/api/voice-command")
async def handle_command(token: str) -> str:
    """Handle incoming voice requests."""
    def inner_helper(val: str) -> str:
        return val.strip()

    if not verify_api_token(token):
        return ""
    return inner_helper("ok")

class Runner:
    """Executes commands."""

    def execute(self, cmd: str) -> str:
        return self.format_cmd(cmd)

    def format_cmd(self, cmd: str) -> str:
        return cmd.upper()
'''
    parsed = parse_source_file("snap-1", "app/routes.py", "python", code)
    assert not parsed.has_syntax_errors

    by_qname = {s.qualified_name: s for s in parsed.symbols}
    assert "handle_command" in by_qname
    assert by_qname["handle_command"].start_line == 3
    assert "Handle incoming voice requests." in by_qname["handle_command"].docstring
    assert "handle_command.inner_helper" in by_qname
    assert "Runner" in by_qname
    assert "Runner.execute" in by_qname
    assert by_qname["Runner.execute"].symbol_type == "method"

    rel_tuples = {(r.type, r.source_symbol, r.target_symbol) for r in parsed.relationships}
    assert ("IMPORTS", "app/routes.py", "app.auth.verify_api_token") in rel_tuples
    assert ("ROUTE_HANDLES", "POST /api/voice-command", "handle_command") in rel_tuples
    assert ("DEFINES", "app/routes.py", "handle_command") in rel_tuples
    assert ("DEFINES", "handle_command", "handle_command.inner_helper") in rel_tuples
    assert ("CALLS", "handle_command", "verify_api_token") in rel_tuples
    assert ("CALLS", "Runner.execute", "format_cmd") in rel_tuples


def test_parse_python_test_file_emits_tests_edges() -> None:
    code = """from app.router import route_request

def test_fallback():
    route_request("hello", "tok")
"""
    parsed = parse_source_file("snap-t", "tests/test_router.py", "python", code)
    tests_edges = [r for r in parsed.relationships if r.type == "TESTS"]
    assert any(r.source_symbol == "test_fallback" and r.target_symbol == "route_request" for r in tests_edges)


def test_parse_python_malformed_syntax_keeps_valid_symbols() -> None:
    broken = """def good_function():
    return 42

def broken_function(
    # unclosed paren
    return 0
"""
    parsed = parse_source_file("snap-b", "app/broken.py", "python", broken)
    assert parsed.has_syntax_errors is True
    assert len(parsed.warnings) >= 1
    assert any(s.name == "good_function" for s in parsed.symbols)


def test_parse_typescript_and_routes_and_tests() -> None:
    ts_code = """import { helper } from "./helper";

export interface VoiceResponse {
  status: string;
}

export type Mode = "cloud" | "local";

export class VoiceService {
  send(cmd: string): string {
    return helper(cmd);
  }
}

export const buildPayload = (cmd: string) => {
  return { command: cmd };
};

export function submit(cmd: string): VoiceResponse {
  buildPayload(cmd);
  return { status: "ok" };
}

app.post("/api/voice-command", submit);

test("submits voice command", () => {
  submit("ping");
});
"""
    parsed = parse_source_file("snap-ts", "frontend/src/apiClient.test.ts", "typescript", ts_code)
    assert not parsed.has_syntax_errors

    by_qname = {s.qualified_name: s for s in parsed.symbols}
    assert "VoiceResponse" in by_qname
    assert by_qname["VoiceResponse"].symbol_type == "interface"
    assert "Mode" in by_qname
    assert by_qname["Mode"].symbol_type == "type"
    assert "VoiceService" in by_qname
    assert "VoiceService.send" in by_qname
    assert "buildPayload" in by_qname
    assert "submit" in by_qname

    rels = {(r.type, r.source_symbol, r.target_symbol) for r in parsed.relationships}
    assert ("IMPORTS", "frontend/src/apiClient.test.ts", "./helper") in rels
    assert ("CALLS", "VoiceService.send", "helper") in rels
    assert ("CALLS", "submit", "buildPayload") in rels
    assert ("ROUTE_HANDLES", "POST /api/voice-command", "submit") in rels
    assert ("TESTS", "test:submits voice command", "submit") in rels


def test_parse_non_code_files_safe() -> None:
    for path, lang, content in (
        ("README.md", "markdown", "# Title\n\nSome docs.\n"),
        ("config.json", "json", '{"a": 1}\n'),
        ("settings.yaml", "yaml", "debug: true\n"),
        ("schema.sql", "sql", "SELECT 1;\n"),
    ):
        parsed = parse_source_file("snap-nc", path, lang, content)
        assert not parsed.has_syntax_errors
        assert parsed.relationships == []


def test_chunk_file_preserves_boundaries_and_splits_oversized() -> None:
    # Build a 65-line Python function to force window splitting with max_chunk_lines=25
    body_lines = [f"    total += {i}" for i in range(1, 61)]
    code = "\n".join(
        [
            "def huge_function(start: int) -> int:",
            "    total = start",
            *body_lines,
            "    return total",
        ]
    )
    parsed = parse_source_file("snap-c", "app/huge.py", "python", code)
    chunks = chunk_file(
        snapshot_id="snap-c",
        repository_id="repo-1",
        commit_sha="abc123",
        file_path="app/huge.py",
        language="python",
        content=code,
        symbols=parsed.symbols,
        max_chunk_lines=25,
    )
    assert len(chunks) >= 3
    assert chunks[0].start_line == 1
    assert chunks[-1].end_line == len(code.splitlines())
    for ch in chunks:
        assert ch.symbol_name == "huge_function"
        assert (ch.end_line - ch.start_line + 1) <= 25
        assert ch.content.startswith("# File: app/huge.py | Symbol: huge_function")
        assert ch.chunk_id == make_chunk_id("snap-c", "app/huge.py", "huge_function", ch.start_line, ch.end_line)


def test_chunk_file_empty_and_markdown() -> None:
    assert chunk_file("s", "r", "c", "empty.py", "python", "   \n\n", []) == []

    md = "# Heading\n\n" + "\n".join(f"Line {i}" for i in range(30))
    chunks = chunk_file("s", "r", "c", "README.md", "markdown", md, [], max_chunk_lines=15)
    assert len(chunks) >= 2
    assert all(ch.symbol_type == "section" for ch in chunks)
