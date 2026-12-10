"""Part G chunking experiment: chapter (##) vs subsection (###) on Questions 15-35."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Literal

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from qdrant_client import QdrantClient

from scripts.run_eval import ANSWERABLE_QUESTIONS, _check_citations
from src.agent.graph import build_agent_graph
from src.config import get_settings
from src.ingestion.embedder import get_embedding_service
from src.ingestion.indexer import index_documents
from src.mcp_server.server import set_knowledge_store
from src.retrieval.store import KnowledgeStore

HANDBOOK_QUESTIONS = [q for q in ANSWERABLE_QUESTIONS if 15 <= q.qid <= 35]


def evaluate_chunk_mode(mode: Literal["chapter", "subsection"], qdrant: QdrantClient) -> dict:
    cfg = get_settings()
    embedder = get_embedding_service()
    collection = f"exp_{mode}"

    idx_info = index_documents(
        settings=cfg,
        embedder=embedder,
        client=qdrant,
        chunk_mode=mode,
        collection_name=collection,
        save_catalog=True,
    )
    store = KnowledgeStore(
        settings=cfg,
        embedder=embedder,
        qdrant=qdrant,
        collection_name=collection,
    )
    set_knowledge_store(store)
    graph = build_agent_graph(cfg)

    chapter_hit_at_5 = 0
    hit_at_5 = 0
    top1_citation_ok = 0
    answer_and_cit_ok = 0
    rows: list[dict] = []

    print(f"[{mode}] indexed {idx_info['total_chunks']} chunks; evaluating {len(HANDBOOK_QUESTIONS)} questions...", flush=True)
    for q in HANDBOOK_QUESTIONS:
        chunks = store.search(query=q.question, user_team="general", top_k=5)
        expected_substrings = [
            opt for opt in q.citation_options
        ]
        in_chapter_top5 = any(
            all(term.lower() in f"{c.title} {c.section} {c.text}".lower() for term in opt)
            for c in chunks
            for opt in expected_substrings
        )
        in_top5 = any(
            all(term.lower() in f"{c.title} {c.section}".lower() for term in opt)
            for c in chunks
            for opt in expected_substrings
        )
        in_top1 = bool(chunks) and any(
            all(term.lower() in f"{chunks[0].title} {chunks[0].section}".lower() for term in opt)
            for opt in expected_substrings
        )

        res = graph.invoke({"question": q.question, "user_team": "general"})
        ans_ok = (not res.get("refused")) and all(t.lower() in res["answer"].lower() for t in q.answer_terms)
        cit_ok = _check_citations(res.get("citations", []), res["answer"], q.citation_options)

        if in_chapter_top5:
            chapter_hit_at_5 += 1
        if in_top5:
            hit_at_5 += 1
        if in_top1:
            top1_citation_ok += 1
        if ans_ok and cit_ok:
            answer_and_cit_ok += 1

        rows.append(
            {
                "id": q.qid,
                "chapter_hit_at_5": in_chapter_top5,
                "hit_at_5": in_top5,
                "top1_citation_ok": in_top1,
                "end_to_end_ok": ans_ok and cit_ok,
                "top1_section": chunks[0].section if chunks else "",
            }
        )

    total = len(HANDBOOK_QUESTIONS)
    return {
        "mode": mode,
        "total_chunks": idx_info["total_chunks"],
        "questions": total,
        "chapter_hit_at_5": chapter_hit_at_5,
        "chapter_hit_at_5_pct": round(100.0 * chapter_hit_at_5 / total, 1),
        "hit_at_5": hit_at_5,
        "hit_at_5_pct": round(100.0 * hit_at_5 / total, 1),
        "top1_subsection_citation_ok": top1_citation_ok,
        "top1_subsection_citation_pct": round(100.0 * top1_citation_ok / total, 1),
        "end_to_end_passed": answer_and_cit_ok,
        "end_to_end_pct": round(100.0 * answer_and_cit_ok / total, 1),
        "details": rows,
    }


def main() -> None:
    qdrant = QdrantClient(":memory:")
    chapter_res = evaluate_chunk_mode("chapter", qdrant)
    # Run subsection second so catalog.json finishes in subsection mode.
    subsection_res = evaluate_chunk_mode("subsection", qdrant)

    summary = {"chapter": chapter_res, "subsection": subsection_res}
    out = ROOT / "data" / "chunking_experiment.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(summary, indent=2), encoding="utf-8")
    print(json.dumps(
        {
            k: {m: v[m] for m in ("mode", "total_chunks", "chapter_hit_at_5", "chapter_hit_at_5_pct", "hit_at_5", "hit_at_5_pct", "top1_subsection_citation_ok", "top1_subsection_citation_pct", "end_to_end_passed", "end_to_end_pct")}
            for k, v in summary.items()
        },
        indent=2,
    ))


if __name__ == "__main__":
    main()
