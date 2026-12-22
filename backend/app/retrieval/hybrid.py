"""Hybrid retrieval combining SQLite FTS5, Qdrant dense search, RRF, and 1-hop graph expansion."""

from __future__ import annotations

from app.database.db import Database
from app.models.schemas import CodeChunkOut, RetrievalMode, RetrievedChunk
from app.retrieval.embeddings import tokenize_code_text
from app.retrieval.vector_store import QdrantVectorStore

_STOP_SYMBOLS = {
    "get",
    "set",
    "run",
    "init",
    "main",
    "self",
    "cls",
    "none",
    "true",
    "false",
    "print",
    "len",
    "str",
    "int",
    "list",
    "dict",
    "open",
}


def reciprocal_rank_fusion(
    ranked_lists: list[list[tuple[str, float]]],
    k: int = 60,
) -> list[tuple[str, float]]:
    """Fuse multiple ranked (item_id, raw_score) lists using Reciprocal Rank Fusion.

    RRF score(d) = sum_{l in ranked_lists} 1 / (k + rank_l(d)), where rank_l is 1-based.
    Duplicate IDs within a single ranked list only keep their best (lowest) rank.
    """
    scores: dict[str, float] = {}
    for ranked in ranked_lists:
        seen_in_list: set[str] = set()
        for rank_idx, (item_id, _raw_score) in enumerate(ranked, start=1):
            if item_id in seen_in_list:
                continue
            seen_in_list.add(item_id)
            scores[item_id] = scores.get(item_id, 0.0) + (1.0 / (k + rank_idx))

    return sorted(scores.items(), key=lambda pair: (-pair[1], pair[0]))


class HybridRetriever:
    """Snapshot-scoped retriever supporting lexical, dense, hybrid, and hybrid_graph modes."""

    def __init__(self, db: Database, vector_store: QdrantVectorStore) -> None:
        self.db = db
        self.vector_store = vector_store

    def _expand_graph(
        self,
        *,
        query: str,
        snapshot_id: str,
        seed_chunks: list[CodeChunkOut],
        existing_ids: set[str],
        max_expanded: int,
    ) -> list[RetrievedChunk]:
        if max_expanded <= 0:
            return []

        candidate_symbols: list[str] = []
        seen_symbols: set[str] = set()

        def _add_symbol(sym: str) -> None:
            clean = sym.strip()
            if not clean:
                return
            short = clean.split(".")[-1]
            if len(short) < 3 or short.lower() in _STOP_SYMBOLS:
                return
            for s in (clean, short):
                if s not in seen_symbols:
                    seen_symbols.add(s)
                    candidate_symbols.append(s)

        for chunk in seed_chunks[:4]:
            if chunk.symbol_type not in {"module", "file", "markdown", "doc"}:
                _add_symbol(chunk.symbol_name)

        # Also check if the query names a known symbol directly
        for tok in tokenize_code_text(query):
            if len(tok) >= 4 and tok not in _STOP_SYMBOLS:
                _add_symbol(tok)

        expanded_chunks: list[CodeChunkOut] = []
        added_ids = set(existing_ids)

        def _add_chunk(chunk: CodeChunkOut) -> None:
            if len(expanded_chunks) >= max_expanded:
                return
            if chunk.chunk_id in added_ids:
                return
            added_ids.add(chunk.chunk_id)
            expanded_chunks.append(chunk)

        query_low = query.lower()
        wants_tests = any(w in query_low for w in ("test", "tests", "tested", "verify", "coverage"))

        for sym in candidate_symbols[:6]:
            if len(expanded_chunks) >= max_expanded:
                break

            callers = self.db.get_callers(snapshot_id, sym, limit=6)
            callees = self.db.get_callees(snapshot_id, sym, limit=6)
            refs = self.db.find_references(snapshot_id, sym, limit=6)
            tests = self.db.search_tests(snapshot_id, sym, limit=6) if wants_tests else []

            related_rels = tests + callers + callees + refs
            for rel in related_rels:
                if len(expanded_chunks) >= max_expanded:
                    break
                # Try resolving source symbol chunk (caller/test) and target symbol chunk (callee)
                for target in (rel.source_symbol, rel.target_symbol):
                    short = target.split(".")[-1]
                    if short.lower() in _STOP_SYMBOLS or len(short) < 3:
                        continue
                    matches = self.db.get_chunks_by_symbol(snapshot_id, short, limit=2)
                    for m in matches:
                        _add_chunk(m)
                if len(expanded_chunks) < max_expanded and rel.file_path:
                    file_chunks = self.db.get_chunks_for_snapshot(
                        snapshot_id, file_path=rel.file_path
                    )
                    for fc in file_chunks:
                        if fc.start_line <= rel.line_number <= fc.end_line:
                            _add_chunk(fc)
                            break

        # Expand 1-hop via imports from top seed files
        if len(expanded_chunks) < max_expanded:
            for chunk in seed_chunks[:2]:
                imports = self.db.list_imports(snapshot_id, file_path=chunk.file_path)
                for imp in imports[:6]:
                    if len(expanded_chunks) >= max_expanded:
                        break
                    target_short = imp.target_symbol.split(".")[-1]
                    if len(target_short) < 3:
                        continue
                    for m in self.db.get_chunks_by_symbol(snapshot_id, target_short, limit=1):
                        _add_chunk(m)

        return [
            RetrievedChunk(
                chunk=ch,
                score=round(max(0.005, 0.015 - idx * 0.001), 6),
                retrieval_source="graph_expansion",
                rank=None,
            )
            for idx, ch in enumerate(expanded_chunks)
        ]

    def retrieve(
        self,
        query: str,
        *,
        repository_id: str,
        commit_sha: str,
        snapshot_id: str,
        mode: RetrievalMode = "hybrid_graph",
        top_k: int = 6,
    ) -> list[RetrievedChunk]:
        """Retrieve ranked code chunks strictly scoped to the given repository snapshot."""
        if not query.strip() or top_k <= 0:
            return []

        candidate_limit = max(12, top_k * 3)

        if mode == "lexical":
            fts_hits = self.db.fts_search(
                repository_id=repository_id,
                commit_sha=commit_sha,
                query=query,
                limit=top_k,
            )
            return [
                RetrievedChunk(
                    chunk=chunk,
                    score=round(score, 6),
                    retrieval_source="lexical",
                    rank=idx,
                )
                for idx, (chunk, score) in enumerate(fts_hits, start=1)
            ]

        if mode == "dense":
            dense_hits = self.vector_store.search(
                query,
                repository_id=repository_id,
                commit_sha=commit_sha,
                limit=top_k,
            )
            chunk_ids = [cid for cid, _ in dense_hits]
            chunks_by_id = {c.chunk_id: c for c in self.db.get_chunks_by_ids(chunk_ids)}
            results: list[RetrievedChunk] = []
            for idx, (cid, score) in enumerate(dense_hits, start=1):
                chunk = chunks_by_id.get(cid)
                if chunk is None or chunk.snapshot_id != snapshot_id:
                    continue
                results.append(
                    RetrievedChunk(
                        chunk=chunk,
                        score=round(score, 6),
                        retrieval_source="dense",
                        rank=idx,
                    )
                )
            return results[:top_k]

        # hybrid or hybrid_graph
        fts_hits = self.db.fts_search(
            repository_id=repository_id,
            commit_sha=commit_sha,
            query=query,
            limit=candidate_limit,
        )
        dense_hits = self.vector_store.search(
            query,
            repository_id=repository_id,
            commit_sha=commit_sha,
            limit=candidate_limit,
        )

        lexical_ranked = [(chunk.chunk_id, score) for chunk, score in fts_hits]
        fused = reciprocal_rank_fusion([dense_hits, lexical_ranked], k=60)

        fused_ids = [cid for cid, _ in fused]
        chunks_by_id = {c.chunk_id: c for c in self.db.get_chunks_by_ids(fused_ids)}

        base_results: list[RetrievedChunk] = []
        for cid, rrf_score in fused:
            chunk = chunks_by_id.get(cid)
            if chunk is None or chunk.snapshot_id != snapshot_id:
                continue
            base_results.append(
                RetrievedChunk(
                    chunk=chunk,
                    score=round(rrf_score, 6),
                    retrieval_source="hybrid",
                    rank=len(base_results) + 1,
                )
            )
            if len(base_results) >= top_k:
                break

        if mode == "hybrid":
            return base_results

        # hybrid_graph: bounded 1-hop expansion preserving primary top results
        # If caller asked for top_k, reserve up to ~1/3 (at least 1, max 3) slots when graph finds
        # relevant neighbors, OR append up to max_expanded beyond top_k for broader recall while
        # keeping final list bounded. Keeping top_k primary + up to min(3, max(1, top_k // 2))
        # expanded ensures callers asking for top_k still see graph neighbors without displacing
        # strong primary hits, while total list remains bounded.
        max_expanded = min(3, max(1, top_k // 2))
        existing_ids = {r.chunk.chunk_id for r in base_results}
        expanded = self._expand_graph(
            query=query,
            snapshot_id=snapshot_id,
            seed_chunks=[r.chunk for r in base_results],
            existing_ids=existing_ids,
            max_expanded=max_expanded,
        )

        combined = base_results + expanded
        for idx, item in enumerate(combined, start=1):
            item.rank = idx
        return combined
