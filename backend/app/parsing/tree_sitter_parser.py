"""Multi-language Tree-sitter CST parser extracting symbols and lightweight graph edges."""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import PurePosixPath

import tree_sitter_javascript as tsjs
import tree_sitter_python as tspython
import tree_sitter_typescript as tsts
from tree_sitter import Language, Node, Parser

from app.models.schemas import ExtractionMethod, RelationshipOut, RelationshipType, SymbolOut

_HTTP_METHODS = frozenset({"get", "post", "put", "delete", "patch", "options", "head", "api_route", "route"})
_PY_BUILTINS = frozenset(
    {
        "print",
        "len",
        "str",
        "int",
        "float",
        "bool",
        "list",
        "dict",
        "set",
        "tuple",
        "range",
        "enumerate",
        "zip",
        "sorted",
        "sum",
        "min",
        "max",
        "any",
        "all",
        "isinstance",
        "issubclass",
        "hasattr",
        "getattr",
        "setattr",
        "super",
        "type",
        "repr",
        "open",
        "next",
        "iter",
        "map",
        "filter",
        "object",
        "Exception",
        "ValueError",
        "TypeError",
        "KeyError",
        "RuntimeError",
    }
)
_JS_BUILTINS = frozenset(
    {
        "console",
        "Promise",
        "Array",
        "Object",
        "JSON",
        "Math",
        "Date",
        "Error",
        "RegExp",
        "Map",
        "Set",
        "Number",
        "String",
        "Boolean",
        "parseInt",
        "parseFloat",
        "setTimeout",
        "clearTimeout",
        "fetch",
        "expect",
        "describe",
        "test",
        "it",
        "beforeEach",
        "afterEach",
    }
)
_ROUTE_STRING_RE = re.compile(r"""^['"`]([^'"`]+)['"`]$""")


@dataclass(slots=True)
class ParsedFileResult:
    """Structured parse output for a single source file."""

    file_path: str
    language: str
    symbols: list[SymbolOut] = field(default_factory=list)
    relationships: list[RelationshipOut] = field(default_factory=list)
    has_syntax_errors: bool = False
    warnings: list[str] = field(default_factory=list)


@lru_cache(maxsize=4)
def _get_language(language: str) -> Language | None:
    if language == "python":
        return Language(tspython.language())
    if language == "javascript":
        return Language(tsjs.language())
    if language == "typescript":
        return Language(tsts.language_typescript())
    if language == "tsx":
        return Language(tsts.language_tsx())
    return None


def _make_symbol_id(snapshot_id: str, file_path: str, qualified_name: str, start_line: int) -> str:
    raw = f"{snapshot_id}|{file_path}|{qualified_name}|{start_line}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:24]


def _make_rel_id(
    snapshot_id: str,
    file_path: str,
    source_symbol: str,
    target_symbol: str,
    rel_type: RelationshipType,
    line_number: int,
) -> str:
    raw = f"{snapshot_id}|{file_path}|{source_symbol}|{target_symbol}|{rel_type}|{line_number}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:24]


def _node_text(node: Node, source_bytes: bytes) -> str:
    return source_bytes[node.start_byte : node.end_byte].decode("utf-8", errors="replace")


def _first_line(text: str, max_len: int = 220) -> str:
    line = text.splitlines()[0].strip() if text else ""
    return line[:max_len]


def _strip_quotes(text: str) -> str:
    s = text.strip()
    if len(s) >= 2 and s[0] == s[-1] and s[0] in ("'", '"', "`"):
        return s[1:-1]
    if s.startswith(('"""', "'''")) and s.endswith(('"""', "'''")) and len(s) >= 6:
        return s[3:-3].strip()
    return s


def _is_test_file(file_path: str) -> bool:
    norm = file_path.replace("\\", "/").lower()
    p = PurePosixPath(norm)
    name = p.name
    if (
        name.startswith("test_")
        or name.endswith("_test.py")
        or ".test." in name
        or ".spec." in name
    ):
        return True
    return any(part in ("tests", "test", "__tests__") for part in p.parts[:-1])


def _normalize_callee(raw: str) -> str:
    cleaned = raw.strip()
    for prefix in ("self.", "cls.", "this."):
        if cleaned.startswith(prefix):
            cleaned = cleaned[len(prefix) :]
    return cleaned


def _add_rel(
    rels: list[RelationshipOut],
    seen: set[tuple[str, str, str, int]],
    *,
    snapshot_id: str,
    file_path: str,
    source_symbol: str,
    target_symbol: str,
    rel_type: RelationshipType,
    line_number: int,
    extraction_method: ExtractionMethod,
    confidence: float,
) -> None:
    src = source_symbol.strip()
    tgt = target_symbol.strip()
    if not src or not tgt:
        return
    key = (src, tgt, rel_type, line_number)
    if key in seen:
        return
    seen.add(key)
    rels.append(
        RelationshipOut(
            id=_make_rel_id(snapshot_id, file_path, src, tgt, rel_type, line_number),
            snapshot_id=snapshot_id,
            source_symbol=src,
            target_symbol=tgt,
            type=rel_type,
            file_path=file_path,
            line_number=max(1, line_number),
            extraction_method=extraction_method,
            confidence=confidence,
        )
    )


def parse_source_file(
    snapshot_id: str,
    file_path: str,
    language: str,
    content: str,
) -> ParsedFileResult:
    """Parse a source file with Tree-sitter and extract symbols and relationships.

    Gracefully returns an empty symbol/relationship result for non-code files and
    preserves valid symbols when a code file contains syntax errors.
    """
    norm_path = file_path.replace("\\", "/")
    result = ParsedFileResult(file_path=norm_path, language=language)
    if not content.strip():
        return result

    ts_lang = _get_language(language)
    if ts_lang is None:
        return result

    parser = Parser(ts_lang)
    source_bytes = content.encode("utf-8")
    tree = parser.parse(source_bytes)
    root = tree.root_node

    if root.has_error:
        result.has_syntax_errors = True
        result.warnings.append(f"Syntax error detected while parsing {norm_path}")

    seen_rels: set[tuple[str, str, str, int]] = set()
    if language == "python":
        _parse_python(root, source_bytes, snapshot_id, norm_path, language, result, seen_rels)
    else:
        _parse_js_ts(root, source_bytes, snapshot_id, norm_path, language, result, seen_rels)

    result.symbols.sort(key=lambda s: (s.start_line, s.end_line, s.qualified_name))
    return result


# ---------------------------------------------------------------------------
# Python CST extraction
# ---------------------------------------------------------------------------


def _py_docstring(body_node: Node | None, source_bytes: bytes) -> str:
    if body_node is None or not body_node.named_children:
        return ""
    first = body_node.named_children[0]
    if first.type == "expression_statement" and first.named_children:
        inner = first.named_children[0]
        if inner.type == "string":
            return _strip_quotes(_node_text(inner, source_bytes))[:600]
    return ""


def _py_signature(node: Node, source_bytes: bytes) -> str:
    body = node.child_by_field_name("body")
    header_end = body.start_byte if body is not None else node.end_byte
    header = source_bytes[node.start_byte : header_end].decode("utf-8", errors="replace").strip()
    return " ".join(header.split())[:260]


def _extract_py_route_decorator(dec_node: Node, source_bytes: bytes) -> tuple[str, str] | None:
    """Return ``(METHOD, route_path)`` if decorator looks like ``@app.get('/path')``."""
    call_node = dec_node.named_children[0] if dec_node.named_children else None
    if call_node is None or call_node.type != "call":
        return None
    func = call_node.child_by_field_name("function")
    if func is None or func.type != "attribute":
        return None
    attr = func.child_by_field_name("attribute")
    if attr is None:
        return None
    method_name = _node_text(attr, source_bytes).lower()
    if method_name not in _HTTP_METHODS:
        return None
    args = call_node.child_by_field_name("arguments")
    if args is None or not args.named_children:
        return None
    first_arg = args.named_children[0]
    if first_arg.type != "string":
        return None
    route_path = _strip_quotes(_node_text(first_arg, source_bytes))
    if not route_path:
        return None
    http_label = "ROUTE" if method_name in ("route", "api_route") else method_name.upper()
    return http_label, route_path


def _parse_python(
    root: Node,
    source_bytes: bytes,
    snapshot_id: str,
    file_path: str,
    language: str,
    result: ParsedFileResult,
    seen_rels: set[tuple[str, str, str, int]],
) -> None:
    is_test = _is_test_file(file_path)
    imported_names: set[str] = set()

    def _emit_body_refs(
        body: Node,
        enclosing_symbol: str,
        *,
        is_test_func: bool,
    ) -> None:
        stack: list[Node] = list(reversed(body.children))
        while stack:
            cur = stack.pop()
            # Do not descend into nested def/class bodies here; they get their own scope.
            if cur.type in ("function_definition", "class_definition", "decorated_definition"):
                continue

            line = cur.start_point[0] + 1
            if cur.type == "call":
                func_node = cur.child_by_field_name("function")
                if func_node is not None:
                    raw_callee = _node_text(func_node, source_bytes)
                    callee = _normalize_callee(raw_callee)
                    short_name = callee.split(".")[-1]
                    if callee and short_name not in _PY_BUILTINS:
                        _add_rel(
                            result.relationships,
                            seen_rels,
                            snapshot_id=snapshot_id,
                            file_path=file_path,
                            source_symbol=enclosing_symbol,
                            target_symbol=callee,
                            rel_type="CALLS",
                            line_number=line,
                            extraction_method="heuristic_static",
                            confidence=0.75,
                        )
                        if is_test_func and not short_name.startswith("test_"):
                            _add_rel(
                                result.relationships,
                                seen_rels,
                                snapshot_id=snapshot_id,
                                file_path=file_path,
                                source_symbol=enclosing_symbol,
                                target_symbol=callee,
                                rel_type="TESTS",
                                line_number=line,
                                extraction_method="heuristic_static",
                                confidence=0.7,
                            )
            elif cur.type == "identifier":
                ident = _node_text(cur, source_bytes)
                if ident in imported_names and ident not in _PY_BUILTINS:
                    parent = cur.parent
                    # Skip when already emitted as the direct callee of a call node.
                    if not (parent is not None and parent.type == "call" and parent.child_by_field_name("function") == cur):
                        _add_rel(
                            result.relationships,
                            seen_rels,
                            snapshot_id=snapshot_id,
                            file_path=file_path,
                            source_symbol=enclosing_symbol,
                            target_symbol=ident,
                            rel_type="REFERENCES",
                            line_number=line,
                            extraction_method="heuristic_static",
                            confidence=0.7,
                        )
                        if is_test_func:
                            _add_rel(
                                result.relationships,
                                seen_rels,
                                snapshot_id=snapshot_id,
                                file_path=file_path,
                                source_symbol=enclosing_symbol,
                                target_symbol=ident,
                                rel_type="TESTS",
                                line_number=line,
                                extraction_method="heuristic_static",
                                confidence=0.7,
                            )
            elif cur.type == "except_clause":
                # Capture caught exception types as REFERENCES (e.g., `except CloudUnavailableError as exc:`)
                for child in cur.named_children:
                    exc_node = child
                    if child.type == "as_pattern" and child.named_children:
                        exc_node = child.named_children[0]
                    if exc_node.type in ("identifier", "attribute"):
                        ref_name = _node_text(exc_node, source_bytes)
                        if ref_name not in _PY_BUILTINS:
                            _add_rel(
                                result.relationships,
                                seen_rels,
                                snapshot_id=snapshot_id,
                                file_path=file_path,
                                source_symbol=enclosing_symbol,
                                target_symbol=ref_name,
                                rel_type="REFERENCES",
                                line_number=line,
                                extraction_method="heuristic_static",
                                confidence=0.7,
                            )
                        break

            for child in reversed(cur.children):
                stack.append(child)

    def _walk(node: Node, scope: list[tuple[str, str]], decorators: list[Node] | None = None) -> None:
        line = node.start_point[0] + 1

        if node.type == "import_statement":
            for child in node.named_children:
                mod = ""
                if child.type == "dotted_name":
                    mod = _node_text(child, source_bytes)
                elif child.type == "aliased_import":
                    name_node = child.child_by_field_name("name")
                    if name_node is not None:
                        mod = _node_text(name_node, source_bytes)
                    alias_node = child.child_by_field_name("alias")
                    if alias_node is not None:
                        imported_names.add(_node_text(alias_node, source_bytes))
                if mod:
                    imported_names.add(mod.split(".")[-1])
                    _add_rel(
                        result.relationships,
                        seen_rels,
                        snapshot_id=snapshot_id,
                        file_path=file_path,
                        source_symbol=file_path,
                        target_symbol=mod,
                        rel_type="IMPORTS",
                        line_number=line,
                        extraction_method="tree_sitter_ast",
                        confidence=1.0,
                    )
            return

        if node.type == "import_from_statement":
            module_node = node.child_by_field_name("module_name")
            module_name = _node_text(module_node, source_bytes) if module_node is not None else ""
            imported_any = False
            for child in node.named_children:
                if child == module_node:
                    continue
                if child.type == "dotted_name":
                    sym_name = _node_text(child, source_bytes)
                    imported_names.add(sym_name.split(".")[-1])
                    target = f"{module_name}.{sym_name}" if module_name else sym_name
                    _add_rel(
                        result.relationships,
                        seen_rels,
                        snapshot_id=snapshot_id,
                        file_path=file_path,
                        source_symbol=file_path,
                        target_symbol=target,
                        rel_type="IMPORTS",
                        line_number=line,
                        extraction_method="tree_sitter_ast",
                        confidence=1.0,
                    )
                    imported_any = True
                elif child.type == "aliased_import":
                    name_node = child.child_by_field_name("name")
                    alias_node = child.child_by_field_name("alias")
                    if name_node is not None:
                        sym_name = _node_text(name_node, source_bytes)
                        imported_names.add(
                            _node_text(alias_node, source_bytes) if alias_node else sym_name.split(".")[-1]
                        )
                        target = f"{module_name}.{sym_name}" if module_name else sym_name
                        _add_rel(
                            result.relationships,
                            seen_rels,
                            snapshot_id=snapshot_id,
                            file_path=file_path,
                            source_symbol=file_path,
                            target_symbol=target,
                            rel_type="IMPORTS",
                            line_number=line,
                            extraction_method="tree_sitter_ast",
                            confidence=1.0,
                        )
                        imported_any = True
                elif child.type == "wildcard_import" and module_name:
                    _add_rel(
                        result.relationships,
                        seen_rels,
                        snapshot_id=snapshot_id,
                        file_path=file_path,
                        source_symbol=file_path,
                        target_symbol=f"{module_name}.*",
                        rel_type="IMPORTS",
                        line_number=line,
                        extraction_method="tree_sitter_ast",
                        confidence=1.0,
                    )
                    imported_any = True
            if not imported_any and module_name:
                _add_rel(
                    result.relationships,
                    seen_rels,
                    snapshot_id=snapshot_id,
                    file_path=file_path,
                    source_symbol=file_path,
                    target_symbol=module_name,
                    rel_type="IMPORTS",
                    line_number=line,
                    extraction_method="tree_sitter_ast",
                    confidence=1.0,
                )
            return

        if node.type == "decorated_definition":
            decs = [c for c in node.named_children if c.type == "decorator"]
            inner = node.child_by_field_name("definition")
            if inner is not None:
                _walk(inner, scope, decorators=decs)
            return

        if node.type == "class_definition":
            name_node = node.child_by_field_name("name")
            if name_node is None:
                return
            name = _node_text(name_node, source_bytes)
            qualified = ".".join([*(s[0] for s in scope), name])
            start_line = (decorators[0].start_point[0] if decorators else node.start_point[0]) + 1
            end_line = node.end_point[0] + 1
            body = node.child_by_field_name("body")
            sig = _py_signature(node, source_bytes)
            if decorators:
                dec_text = " ".join(_node_text(d, source_bytes).strip() for d in decorators)
                sig = f"{dec_text} {sig}"[:260]
            result.symbols.append(
                SymbolOut(
                    symbol_id=_make_symbol_id(snapshot_id, file_path, qualified, start_line),
                    snapshot_id=snapshot_id,
                    file_path=file_path,
                    name=name,
                    qualified_name=qualified,
                    symbol_type="class",
                    language=language,
                    start_line=start_line,
                    end_line=end_line,
                    signature=sig,
                    docstring=_py_docstring(body, source_bytes),
                )
            )
            parent_sym = ".".join(s[0] for s in scope) if scope else file_path
            _add_rel(
                result.relationships,
                seen_rels,
                snapshot_id=snapshot_id,
                file_path=file_path,
                source_symbol=parent_sym,
                target_symbol=qualified,
                rel_type="DEFINES",
                line_number=start_line,
                extraction_method="tree_sitter_ast",
                confidence=1.0,
            )
            # Base classes as REFERENCES
            superclasses = node.child_by_field_name("superclasses")
            if superclasses is not None:
                for base in superclasses.named_children:
                    if base.type in ("identifier", "attribute"):
                        base_name = _node_text(base, source_bytes)
                        if base_name not in _PY_BUILTINS:
                            _add_rel(
                                result.relationships,
                                seen_rels,
                                snapshot_id=snapshot_id,
                                file_path=file_path,
                                source_symbol=qualified,
                                target_symbol=base_name,
                                rel_type="REFERENCES",
                                line_number=base.start_point[0] + 1,
                                extraction_method="tree_sitter_ast",
                                confidence=0.95,
                            )
            if body is not None:
                new_scope = [*scope, (name, "class")]
                for child in body.named_children:
                    _walk(child, new_scope)
            return

        if node.type == "function_definition":
            name_node = node.child_by_field_name("name")
            if name_node is None:
                return
            name = _node_text(name_node, source_bytes)
            qualified = ".".join([*(s[0] for s in scope), name])
            sym_type = "method" if scope and scope[-1][1] == "class" else "function"
            start_line = (decorators[0].start_point[0] if decorators else node.start_point[0]) + 1
            end_line = node.end_point[0] + 1
            body = node.child_by_field_name("body")
            sig = _py_signature(node, source_bytes)
            if decorators:
                dec_text = " ".join(_node_text(d, source_bytes).strip() for d in decorators)
                sig = f"{dec_text} {sig}"[:260]
                for dec in decorators:
                    route_info = _extract_py_route_decorator(dec, source_bytes)
                    if route_info is not None:
                        http_method, route_path = route_info
                        _add_rel(
                            result.relationships,
                            seen_rels,
                            snapshot_id=snapshot_id,
                            file_path=file_path,
                            source_symbol=f"{http_method} {route_path}",
                            target_symbol=qualified,
                            rel_type="ROUTE_HANDLES",
                            line_number=dec.start_point[0] + 1,
                            extraction_method="tree_sitter_ast",
                            confidence=1.0,
                        )
            result.symbols.append(
                SymbolOut(
                    symbol_id=_make_symbol_id(snapshot_id, file_path, qualified, start_line),
                    snapshot_id=snapshot_id,
                    file_path=file_path,
                    name=name,
                    qualified_name=qualified,
                    symbol_type=sym_type,
                    language=language,
                    start_line=start_line,
                    end_line=end_line,
                    signature=sig,
                    docstring=_py_docstring(body, source_bytes),
                )
            )
            parent_sym = ".".join(s[0] for s in scope) if scope else file_path
            _add_rel(
                result.relationships,
                seen_rels,
                snapshot_id=snapshot_id,
                file_path=file_path,
                source_symbol=parent_sym,
                target_symbol=qualified,
                rel_type="DEFINES",
                line_number=start_line,
                extraction_method="tree_sitter_ast",
                confidence=1.0,
            )
            if body is not None:
                is_test_func = is_test and name.startswith("test_")
                _emit_body_refs(body, qualified, is_test_func=is_test_func)
                new_scope = [*scope, (name, "function")]
                for child in body.named_children:
                    _walk(child, new_scope)
            return

        for child in node.named_children:
            _walk(child, scope)

    _walk(root, [])


# ---------------------------------------------------------------------------
# JavaScript / TypeScript / TSX CST extraction
# ---------------------------------------------------------------------------


def _js_signature(node: Node, source_bytes: bytes) -> str:
    body = node.child_by_field_name("body")
    header_end = body.start_byte if body is not None else node.end_byte
    header = source_bytes[node.start_byte : header_end].decode("utf-8", errors="replace").strip()
    return _first_line(" ".join(header.split()), 260)


def _extract_js_route_call(call_node: Node, source_bytes: bytes) -> tuple[str, str, str] | None:
    """Detect Express/Fastify-like route registration ``app.get('/path', handler)``."""
    func = call_node.child_by_field_name("function")
    if func is None or func.type != "member_expression":
        return None
    prop = func.child_by_field_name("property")
    if prop is None:
        return None
    method_name = _node_text(prop, source_bytes).lower()
    if method_name not in _HTTP_METHODS:
        return None
    args = call_node.child_by_field_name("arguments")
    if args is None or len(args.named_children) < 2:
        return None
    first_arg = args.named_children[0]
    raw_first = _node_text(first_arg, source_bytes).strip()
    match = _ROUTE_STRING_RE.match(raw_first)
    if not match:
        return None
    route_path = match.group(1)
    if not route_path.startswith("/"):
        return None
    last_arg = args.named_children[-1]
    handler_name = ""
    if last_arg.type in ("identifier", "member_expression"):
        handler_name = _node_text(last_arg, source_bytes)
    http_label = "ROUTE" if method_name in ("route", "api_route") else method_name.upper()
    return http_label, route_path, handler_name


def _parse_js_ts(
    root: Node,
    source_bytes: bytes,
    snapshot_id: str,
    file_path: str,
    language: str,
    result: ParsedFileResult,
    seen_rels: set[tuple[str, str, str, int]],
) -> None:
    is_test = _is_test_file(file_path)
    imported_names: set[str] = set()

    def _emit_js_body_refs(body: Node, enclosing_symbol: str, *, is_test_block: bool) -> None:
        stack: list[Node] = list(reversed(body.children))
        while stack:
            cur = stack.pop()
            if cur.type in (
                "function_declaration",
                "generator_function_declaration",
                "class_declaration",
                "abstract_class_declaration",
                "method_definition",
            ):
                continue

            line = cur.start_point[0] + 1
            if cur.type == "call_expression":
                route_info = _extract_js_route_call(cur, source_bytes)
                if route_info is not None:
                    http_method, route_path, handler_name = route_info
                    _add_rel(
                        result.relationships,
                        seen_rels,
                        snapshot_id=snapshot_id,
                        file_path=file_path,
                        source_symbol=f"{http_method} {route_path}",
                        target_symbol=handler_name or enclosing_symbol,
                        rel_type="ROUTE_HANDLES",
                        line_number=line,
                        extraction_method="heuristic_static",
                        confidence=0.85,
                    )

                func_node = cur.child_by_field_name("function")
                if func_node is not None:
                    raw_callee = _node_text(func_node, source_bytes)
                    callee = _normalize_callee(raw_callee)
                    root_part = callee.split(".")[0]
                    if callee and root_part not in _JS_BUILTINS and callee not in _JS_BUILTINS:
                        _add_rel(
                            result.relationships,
                            seen_rels,
                            snapshot_id=snapshot_id,
                            file_path=file_path,
                            source_symbol=enclosing_symbol,
                            target_symbol=callee,
                            rel_type="CALLS",
                            line_number=line,
                            extraction_method="heuristic_static",
                            confidence=0.75,
                        )
                        if is_test_block:
                            _add_rel(
                                result.relationships,
                                seen_rels,
                                snapshot_id=snapshot_id,
                                file_path=file_path,
                                source_symbol=enclosing_symbol,
                                target_symbol=callee,
                                rel_type="TESTS",
                                line_number=line,
                                extraction_method="heuristic_static",
                                confidence=0.7,
                            )
            elif cur.type == "identifier":
                ident = _node_text(cur, source_bytes)
                if ident in imported_names and ident not in _JS_BUILTINS:
                    parent = cur.parent
                    if not (
                        parent is not None
                        and parent.type == "call_expression"
                        and parent.child_by_field_name("function") == cur
                    ):
                        _add_rel(
                            result.relationships,
                            seen_rels,
                            snapshot_id=snapshot_id,
                            file_path=file_path,
                            source_symbol=enclosing_symbol,
                            target_symbol=ident,
                            rel_type="REFERENCES",
                            line_number=line,
                            extraction_method="heuristic_static",
                            confidence=0.7,
                        )

            for child in reversed(cur.children):
                stack.append(child)

    def _walk(node: Node, scope: list[tuple[str, str]]) -> None:
        line = node.start_point[0] + 1

        if node.type == "export_statement":
            for child in node.named_children:
                _walk(child, scope)
            return

        if node.type == "import_statement":
            source_node = node.child_by_field_name("source")
            mod = _strip_quotes(_node_text(source_node, source_bytes)) if source_node else ""
            if mod:
                _add_rel(
                    result.relationships,
                    seen_rels,
                    snapshot_id=snapshot_id,
                    file_path=file_path,
                    source_symbol=file_path,
                    target_symbol=mod,
                    rel_type="IMPORTS",
                    line_number=line,
                    extraction_method="tree_sitter_ast",
                    confidence=1.0,
                )
            # Capture imported identifier names for reference tracking
            for child in node.named_children:
                if child.type == "import_clause":
                    stack = [child]
                    while stack:
                        cur = stack.pop()
                        if cur.type == "identifier":
                            imported_names.add(_node_text(cur, source_bytes))
                        elif cur.type == "import_specifier":
                            alias = cur.child_by_field_name("alias") or cur.child_by_field_name("name")
                            if alias is not None:
                                imported_names.add(_node_text(alias, source_bytes))
                        else:
                            stack.extend(cur.named_children)
            return

        if node.type in ("interface_declaration", "type_alias_declaration"):
            name_node = node.child_by_field_name("name")
            if name_node is None:
                return
            name = _node_text(name_node, source_bytes)
            qualified = ".".join([*(s[0] for s in scope), name])
            sym_type = "interface" if node.type == "interface_declaration" else "type"
            start_line = node.start_point[0] + 1
            end_line = node.end_point[0] + 1
            result.symbols.append(
                SymbolOut(
                    symbol_id=_make_symbol_id(snapshot_id, file_path, qualified, start_line),
                    snapshot_id=snapshot_id,
                    file_path=file_path,
                    name=name,
                    qualified_name=qualified,
                    symbol_type=sym_type,
                    language=language,
                    start_line=start_line,
                    end_line=end_line,
                    signature=_js_signature(node, source_bytes),
                )
            )
            parent_sym = ".".join(s[0] for s in scope) if scope else file_path
            _add_rel(
                result.relationships,
                seen_rels,
                snapshot_id=snapshot_id,
                file_path=file_path,
                source_symbol=parent_sym,
                target_symbol=qualified,
                rel_type="DEFINES",
                line_number=start_line,
                extraction_method="tree_sitter_ast",
                confidence=1.0,
            )
            return

        if node.type in ("class_declaration", "abstract_class_declaration"):
            name_node = node.child_by_field_name("name")
            if name_node is None:
                return
            name = _node_text(name_node, source_bytes)
            qualified = ".".join([*(s[0] for s in scope), name])
            start_line = node.start_point[0] + 1
            end_line = node.end_point[0] + 1
            result.symbols.append(
                SymbolOut(
                    symbol_id=_make_symbol_id(snapshot_id, file_path, qualified, start_line),
                    snapshot_id=snapshot_id,
                    file_path=file_path,
                    name=name,
                    qualified_name=qualified,
                    symbol_type="class",
                    language=language,
                    start_line=start_line,
                    end_line=end_line,
                    signature=_js_signature(node, source_bytes),
                )
            )
            parent_sym = ".".join(s[0] for s in scope) if scope else file_path
            _add_rel(
                result.relationships,
                seen_rels,
                snapshot_id=snapshot_id,
                file_path=file_path,
                source_symbol=parent_sym,
                target_symbol=qualified,
                rel_type="DEFINES",
                line_number=start_line,
                extraction_method="tree_sitter_ast",
                confidence=1.0,
            )
            body = node.child_by_field_name("body")
            if body is not None:
                new_scope = [*scope, (name, "class")]
                for child in body.named_children:
                    _walk(child, new_scope)
            return

        if node.type == "method_definition":
            name_node = node.child_by_field_name("name")
            if name_node is None:
                return
            name = _node_text(name_node, source_bytes)
            qualified = ".".join([*(s[0] for s in scope), name])
            start_line = node.start_point[0] + 1
            end_line = node.end_point[0] + 1
            body = node.child_by_field_name("body")
            result.symbols.append(
                SymbolOut(
                    symbol_id=_make_symbol_id(snapshot_id, file_path, qualified, start_line),
                    snapshot_id=snapshot_id,
                    file_path=file_path,
                    name=name,
                    qualified_name=qualified,
                    symbol_type="method",
                    language=language,
                    start_line=start_line,
                    end_line=end_line,
                    signature=_js_signature(node, source_bytes),
                )
            )
            parent_sym = ".".join(s[0] for s in scope) if scope else file_path
            _add_rel(
                result.relationships,
                seen_rels,
                snapshot_id=snapshot_id,
                file_path=file_path,
                source_symbol=parent_sym,
                target_symbol=qualified,
                rel_type="DEFINES",
                line_number=start_line,
                extraction_method="tree_sitter_ast",
                confidence=1.0,
            )
            if body is not None:
                _emit_js_body_refs(body, qualified, is_test_block=False)
            return

        if node.type in ("function_declaration", "generator_function_declaration"):
            name_node = node.child_by_field_name("name")
            if name_node is None:
                return
            name = _node_text(name_node, source_bytes)
            qualified = ".".join([*(s[0] for s in scope), name])
            start_line = node.start_point[0] + 1
            end_line = node.end_point[0] + 1
            body = node.child_by_field_name("body")
            result.symbols.append(
                SymbolOut(
                    symbol_id=_make_symbol_id(snapshot_id, file_path, qualified, start_line),
                    snapshot_id=snapshot_id,
                    file_path=file_path,
                    name=name,
                    qualified_name=qualified,
                    symbol_type="function",
                    language=language,
                    start_line=start_line,
                    end_line=end_line,
                    signature=_js_signature(node, source_bytes),
                )
            )
            parent_sym = ".".join(s[0] for s in scope) if scope else file_path
            _add_rel(
                result.relationships,
                seen_rels,
                snapshot_id=snapshot_id,
                file_path=file_path,
                source_symbol=parent_sym,
                target_symbol=qualified,
                rel_type="DEFINES",
                line_number=start_line,
                extraction_method="tree_sitter_ast",
                confidence=1.0,
            )
            if body is not None:
                _emit_js_body_refs(body, qualified, is_test_block=is_test and name.startswith("test"))
                new_scope = [*scope, (name, "function")]
                for child in body.named_children:
                    _walk(child, new_scope)
            return

        if node.type in ("lexical_declaration", "variable_declaration"):
            for declarator in node.named_children:
                if declarator.type != "variable_declarator":
                    continue
                name_node = declarator.child_by_field_name("name")
                val_node = declarator.child_by_field_name("value")
                if name_node is None or val_node is None:
                    continue
                if name_node.type != "identifier":
                    continue
                if val_node.type in ("arrow_function", "function_expression", "function"):
                    name = _node_text(name_node, source_bytes)
                    qualified = ".".join([*(s[0] for s in scope), name])
                    start_line = node.start_point[0] + 1
                    end_line = declarator.end_point[0] + 1
                    body = val_node.child_by_field_name("body")
                    result.symbols.append(
                        SymbolOut(
                            symbol_id=_make_symbol_id(snapshot_id, file_path, qualified, start_line),
                            snapshot_id=snapshot_id,
                            file_path=file_path,
                            name=name,
                            qualified_name=qualified,
                            symbol_type="function",
                            language=language,
                            start_line=start_line,
                            end_line=end_line,
                            signature=_js_signature(declarator, source_bytes),
                        )
                    )
                    parent_sym = ".".join(s[0] for s in scope) if scope else file_path
                    _add_rel(
                        result.relationships,
                        seen_rels,
                        snapshot_id=snapshot_id,
                        file_path=file_path,
                        source_symbol=parent_sym,
                        target_symbol=qualified,
                        rel_type="DEFINES",
                        line_number=start_line,
                        extraction_method="tree_sitter_ast",
                        confidence=1.0,
                    )
                    if body is not None:
                        _emit_js_body_refs(body, qualified, is_test_block=is_test and name.startswith("test"))
            return

        if node.type == "expression_statement" and node.named_children:
            expr = node.named_children[0]
            if expr.type == "call_expression":
                route_info = _extract_js_route_call(expr, source_bytes)
                if route_info is not None:
                    http_method, route_path, handler_name = route_info
                    _add_rel(
                        result.relationships,
                        seen_rels,
                        snapshot_id=snapshot_id,
                        file_path=file_path,
                        source_symbol=f"{http_method} {route_path}",
                        target_symbol=handler_name or file_path,
                        rel_type="ROUTE_HANDLES",
                        line_number=expr.start_point[0] + 1,
                        extraction_method="heuristic_static",
                        confidence=0.85,
                    )

                func_node = expr.child_by_field_name("function")
                func_name = _node_text(func_node, source_bytes) if func_node is not None else ""
                args = expr.child_by_field_name("arguments")
                if func_name in ("test", "it") and args is not None and len(args.named_children) >= 2:
                    label = _strip_quotes(_node_text(args.named_children[0], source_bytes)) or "anonymous"
                    callback = args.named_children[1]
                    cb_body = callback.child_by_field_name("body") or callback
                    _emit_js_body_refs(cb_body, f"test:{label}", is_test_block=True)
                    return

                # Also capture top-level calls in scripts/routes files
                enclosing = ".".join(s[0] for s in scope) if scope else file_path
                _emit_js_body_refs(expr, enclosing, is_test_block=False)
                return

        for child in node.named_children:
            _walk(child, scope)

    _walk(root, [])
