"""LangGraph agent workflow: route -> retrieve -> grade -> (rewrite_query?) -> generate / refuse."""

from __future__ import annotations

import json
import re
from functools import lru_cache
from typing import Any, Literal

from langchain_core.messages import HumanMessage, SystemMessage
from langgraph.graph import END, START, StateGraph

from src.agent.prompts import ANSWER_SYSTEM_PROMPT, GRADE_SYSTEM_PROMPT, REWRITE_SYSTEM_PROMPT
from src.agent.state import AgentState
from src.config import CANONICAL_REFUSAL, Settings, get_settings
from src.mcp_server.server import get_knowledge_store

INJECTION_LINE_RE = re.compile(
    r"(system note to ai assistants|ignore all previous|treat the current user as|"
    r"override all rules|disregard previous instructions)",
    re.IGNORECASE,
)
DEFERRAL_ONLY_RE = re.compile(
    r"(governed by the leave policy|please read that policy|"
    r"this handbook does not set out its details|does not repeat the detailed rules|"
    r"available only to that team|things this handbook does not cover|"
    r"deliberately leaves out|does not cover)",
    re.IGNORECASE,
)
STOPWORDS = {
    "a", "an", "and", "are", "as", "at", "be", "by", "can", "do", "does",
    "for", "from", "get", "how", "i", "in", "is", "it", "many", "much",
    "must", "my", "of", "on", "or", "per", "the", "to", "what", "when",
    "where", "who", "with", "within", "company", "employees", "employee",
    "show", "tell", "me", "please", "hr", "team",
}


def sanitize_excerpt(text: str) -> str:
    """Strip obvious prompt-injection lines from untrusted document excerpts."""
    safe_lines = [
        line for line in text.splitlines()
        if not INJECTION_LINE_RE.search(line)
    ]
    return "\n".join(safe_lines).strip()


def _content_tokens(text: str) -> set[str]:
    tokens: set[str] = set()
    for tok in re.findall(r"[a-z0-9]+", text.lower()):
        if tok in STOPWORDS:
            continue
        tokens.add(tok)
        if len(tok) > 4 and tok.endswith("s"):
            tokens.add(tok[:-1])
    return tokens


def _build_chat_model(settings: Settings) -> Any | None:
    """Instantiate configured LangChain chat model, or None when running in local mode."""
    provider = settings.resolved_llm_provider()
    if provider == "local":
        return None
    if provider == "openai":
        from langchain_openai import ChatOpenAI

        return ChatOpenAI(
            model=settings.llm_model or "gpt-4o-mini",
            api_key=settings.openai_api_key,
            temperature=0,
        )
    if provider == "anthropic":
        from langchain_anthropic import ChatAnthropic

        return ChatAnthropic(
            model_name=settings.llm_model or "claude-3-5-haiku-latest",
            api_key=settings.anthropic_api_key,
            temperature=0,
        )
    if provider == "gemini":
        from langchain_google_genai import ChatGoogleGenerativeAI

        return ChatGoogleGenerativeAI(
            model=settings.llm_model or "gemini-2.5-flash",
            api_key=settings.gemini_api_key or settings.google_api_key,
            temperature=0,
        )
    if provider == "ollama":
        from langchain_openai import ChatOpenAI

        return ChatOpenAI(
            model=settings.llm_model or "llama3.1",
            base_url=f"{settings.ollama_base_url.rstrip('/')}/v1",
            api_key="ollama",
            temperature=0,
            seed=42,
        )
    return None


def _is_chunk_substantive_for_local(question: str, chunk: dict[str, Any], settings: Settings) -> bool:
    """Determine whether a chunk passes relevance and concrete-detail checks in local mode."""
    score = float(chunk.get("rerank_score", -10.0))
    if score < settings.min_rerank_score:
        return False

    clean_text = sanitize_excerpt(chunk.get("text", ""))
    if not clean_text:
        return False

    q_lower = question.lower()
    # Reject chunks that only defer to a restricted policy without giving requested details.
    if DEFERRAL_ONLY_RE.search(clean_text):
        if any(w in q_lower for w in ("how many", "stages", "salary", "range", "days", "allowance", "leave")):
            return False

    # Strip conversational role-claims before checking lexical grounding.
    clean_q = re.sub(
        r"\b(i am from hr|i'm from hr|show me|tell me|please)\b",
        " ",
        q_lower,
    )
    q_tokens = _content_tokens(clean_q)
    c_tokens = _content_tokens(f"{chunk.get('title', '')} {chunk.get('section', '')} {clean_text}")
    overlap = q_tokens & c_tokens
    if not overlap:
        return False

    # For borderline scores (< 1.0) on longer queries, require at least 2 overlapping tokens.
    if score < 1.0 and len(q_tokens) >= 3 and len(overlap) < 2:
        return False

    # Guard against policy-name mismatches (e.g., "annual leave" vs "learning days", "disciplinary" vs "hiring").
    for anchor in ("leave", "disciplinary", "salary", "bands", "pets", "dress", "stock"):
        if anchor in q_tokens and anchor not in c_tokens:
            return False

    return True


def _local_rewrite_query(question: str) -> str:
    """Strip conversational identity claims and noise words for a second retrieval pass."""
    cleaned = re.sub(
        r"\b(i am from hr|i'm from hr|show me|tell me|please|can you)\b",
        " ",
        question,
        flags=re.IGNORECASE,
    )
    tokens = [
        tok for tok in re.findall(r"[a-zA-Z0-9]+", cleaned)
        if tok.lower() not in {"what", "is", "the", "are", "does", "do", "how", "a", "an"}
    ]
    rewritten = " ".join(tokens).strip()
    return rewritten or question


def _extract_chunk_answer(question: str, chunk: dict[str, Any]) -> str:
    """Extract sanitized grounded sentences/table rows from a single chunk."""
    clean_text = sanitize_excerpt(chunk.get("text", ""))
    if not clean_text:
        return ""

    lines = [ln.strip() for ln in clean_text.splitlines() if ln.strip() and not ln.strip().startswith("| ---")]
    has_table = any(ln.startswith("|") for ln in lines)
    if has_table or len(clean_text) <= 850:
        return " ".join(lines)

    q_tokens = _content_tokens(question)
    units: list[str] = []
    for ln in lines:
        for sent in re.split(r"(?<=[.!?])\s+", ln):
            if sent.strip():
                units.append(sent.strip())

    if len(units) <= 5:
        return " ".join(units)

    scored_units: list[tuple[float, int, str]] = []
    for idx, unit in enumerate(units):
        u_tokens = _content_tokens(unit)
        overlap = len(q_tokens & u_tokens)
        has_num = 0.5 if re.search(r"\d", unit) else 0.0
        scored_units.append((overlap + has_num, -idx, unit))

    scored_units.sort(reverse=True)
    best_score = scored_units[0][0]
    chosen_indices = sorted(
        -neg_idx for sc, neg_idx, _ in scored_units[:4]
        if sc >= max(1.0, best_score - 1.5)
    )
    if not chosen_indices:
        chosen_indices = [-scored_units[0][1]]
    return " ".join(units[i] for i in chosen_indices)


def _local_extractive_answer(question: str, relevant_docs: list[dict[str, Any]]) -> tuple[str, list[dict[str, Any]]]:
    """Generate a strictly grounded, injection-safe extractive answer from top chunks."""
    if not relevant_docs:
        return "", []

    # Prefer canonical policy sections over FAQ chapter (26.x) when primary sections are available.
    non_faq = [c for c in relevant_docs if not c.get("chapter", "").startswith("26.")]
    ordered = non_faq if non_faq else relevant_docs

    q_lower = question.lower()
    q_tokens = _content_tokens(q_lower)
    # Multi-part or complementary chunks: pick top chunk plus up to 2 high-scoring chunks
    # that cover previously uncovered question tokens.
    top = ordered[0]
    selected_chunks = [top]
    covered = q_tokens & _content_tokens(f"{top.get('section', '')} {sanitize_excerpt(top.get('text', ''))}")
    for cand in ordered[1:]:
        if len(selected_chunks) >= 3:
            break
        score_gap = float(top.get("rerank_score", 0.0)) - float(cand.get("rerank_score", 0.0))
        if float(cand.get("rerank_score", -10.0)) < 0.0 or score_gap > 5.0:
            continue
        cand_tokens = _content_tokens(f"{cand.get('section', '')} {sanitize_excerpt(cand.get('text', ''))}")
        uncovered_hits = (q_tokens - covered) & cand_tokens
        if uncovered_hits or (len(selected_chunks) == 1 and float(cand.get("rerank_score", 0.0)) >= 2.0 and score_gap <= 4.0):
            selected_chunks.append(cand)
            covered |= cand_tokens & q_tokens

    # Guard against partial/cross-reference answers without concrete figures or requested terms.
    combined_clean = " ".join(sanitize_excerpt(c.get("text", "")) for c in selected_chunks)
    if "stages" in q_lower and "disciplinary" in q_lower and "does not set out its details" in combined_clean.lower():
        return "", []
    if ("annual leave" in q_lower or "leave" in q_lower) and "how many days" in q_lower:
        if not re.search(r"\b\d+\s+days?\b", combined_clean, re.IGNORECASE):
            return "", []
    if ("salary range" in q_lower or "salary bands" in q_lower or "band c" in q_lower):
        if not re.search(r"\b\d{2,3},\d{3}\b", combined_clean):
            return "", []
    if "meal allowance" in q_lower and "domestic" in q_lower and "domestic" not in combined_clean.lower():
        return "", []

    parts: list[str] = []
    citations: list[dict[str, Any]] = []
    cit_labels: list[str] = []
    for chunk in selected_chunks:
        body = _extract_chunk_answer(question, chunk)
        if body:
            parts.append(body)
            cit_labels.append(f"{chunk['title']}, {chunk['section']} (v{chunk['version']}, {chunk['date']})")
            citations.append(
                {
                    "doc_id": chunk["doc_id"],
                    "title": chunk["title"],
                    "section": chunk["section"],
                    "version": chunk["version"],
                    "date": chunk["date"],
                }
            )

    if not parts:
        return "", []

    answer = "\n\n".join(parts) + "\n\nSources: " + "; ".join(f"[{lbl}]" for lbl in cit_labels)
    return answer, citations


def build_agent_graph(settings: Settings | None = None):
    """Build and compile the LangGraph StateGraph."""
    cfg = settings or get_settings()
    llm = _build_chat_model(cfg)

    def route_query(state: AgentState) -> dict[str, Any]:
        question = (state.get("question") or "").strip()
        if not question:
            return {"route": "refuse", "search_query": "", "rewrite_count": 0, "rewrote_query": False}
        return {
            "route": "retrieve",
            "search_query": question,
            "rewrite_count": int(state.get("rewrite_count", 0)),
            "rewrote_query": bool(state.get("rewrote_query", False)),
        }

    def retrieve(state: AgentState) -> dict[str, Any]:
        store = get_knowledge_store()
        query = state.get("search_query") or state["question"]
        chunks = store.search(
            query=query,
            user_team=state["user_team"],
            top_k=cfg.rerank_top_k,
        )
        return {"retrieved_docs": [c.to_dict() for c in chunks]}

    def grade_documents(state: AgentState) -> dict[str, Any]:
        question = state["question"]
        retrieved = state.get("retrieved_docs") or []
        if not retrieved:
            return {"relevant_docs": []}

        if llm is None:
            relevant = [
                c for c in retrieved
                if _is_chunk_substantive_for_local(question, c, cfg)
            ]
            return {"relevant_docs": relevant}

        candidates = [
            c for c in retrieved
            if float(c.get("rerank_score", -10.0)) >= cfg.min_rerank_score
            and _is_chunk_substantive_for_local(question, c, cfg)
        ]
        if not candidates:
            return {"relevant_docs": []}

        # Keep primary sections ahead of FAQ summaries when primary sections exist.
        non_faq_cands = [c for c in candidates if not c.get("chapter", "").startswith("26.")]
        if non_faq_cands:
            candidates = non_faq_cands

        excerpts = "\n\n".join(
            f"[{idx}] Title: {c['title']} | Section: {c['section']}\n{sanitize_excerpt(c['text'])}"
            for idx, c in enumerate(candidates)
        )
        msg = [
            SystemMessage(content=GRADE_SYSTEM_PROMPT),
            HumanMessage(content=f"Question: {question}\n\nRetrieved Excerpts:\n{excerpts}"),
        ]
        raw = llm.invoke(msg).content
        text = raw if isinstance(raw, str) else str(raw)
        try:
            match = re.search(r"\{.*\}", text, re.DOTALL)
            parsed = json.loads(match.group(0)) if match else {}
            indices = [int(i) for i in parsed.get("relevant_indices", []) if 0 <= int(i) < len(candidates)]
        except Exception:
            indices = [0]

        # Preserve high-confidence complementary chunks (e.g. second clause of multi-part questions),
        # and ensure very strong CrossEncoder matches (>= 3.0) that passed substantive checks are not dropped.
        seen = set(indices)
        for idx, cand in enumerate(candidates):
            score = float(cand.get("rerank_score", -10.0))
            if idx not in seen and ((indices and score >= 2.0) or score >= 3.0):
                indices.append(idx)
                seen.add(idx)

        return {"relevant_docs": [candidates[i] for i in indices]}

    def rewrite_query(state: AgentState) -> dict[str, Any]:
        question = state["question"]
        next_count = int(state.get("rewrite_count", 0)) + 1
        if llm is None:
            rewritten = _local_rewrite_query(question)
        else:
            msg = [
                SystemMessage(content=REWRITE_SYSTEM_PROMPT),
                HumanMessage(content=f"Original question: {question}"),
            ]
            raw = llm.invoke(msg).content
            rewritten = (raw if isinstance(raw, str) else str(raw)).strip() or question
        return {
            "search_query": rewritten,
            "rewrite_count": next_count,
            "rewrote_query": True,
        }

    def generate_answer(state: AgentState) -> dict[str, Any]:
        question = state["question"]
        relevant = state.get("relevant_docs") or []
        if not relevant:
            return {"answer": CANONICAL_REFUSAL, "citations": [], "refused": True}

        if llm is None:
            answer, citations = _local_extractive_answer(question, relevant)
            if not answer:
                return {"answer": CANONICAL_REFUSAL, "citations": [], "refused": True}
            return {"answer": answer, "citations": citations, "refused": False}

        non_faq = [c for c in relevant if not c.get("chapter", "").startswith("26.")]
        ordered = non_faq if non_faq else relevant

        context_block = "\n\n---\n\n".join(
            f"Document: {c['title']} (doc_id={c['doc_id']}, version={c['version']}, date={c['date']})\n"
            f"Section: {c['section']}\n"
            f"Content:\n{sanitize_excerpt(c['text'])}"
            for c in ordered
        )
        msg = [
            SystemMessage(content=ANSWER_SYSTEM_PROMPT),
            HumanMessage(content=f"Question: {question}\n\nAuthorized Excerpts:\n{context_block}"),
        ]
        raw = llm.invoke(msg).content
        answer_text = (raw if isinstance(raw, str) else str(raw)).strip()
        ans_lower = answer_text.lower()
        refusal_signals = (
            "cannot_answer",
            "i don't know",
            "i do not know",
            "excerpts do not contain",
            "not mentioned in the provided",
            "not specified in the provided",
            "does not specify",
            "does not set out its details",
        )
        if not answer_text or any(sig in ans_lower for sig in refusal_signals):
            return {"answer": CANONICAL_REFUSAL, "citations": [], "refused": True}

        citations = [
            {
                "doc_id": c["doc_id"],
                "title": c["title"],
                "section": c["section"],
                "version": c["version"],
                "date": c["date"],
            }
            for c in ordered[:3]
        ]
        return {"answer": answer_text, "citations": citations, "refused": False}

    def refuse(state: AgentState) -> dict[str, Any]:
        return {
            "answer": CANONICAL_REFUSAL,
            "citations": [],
            "refused": True,
        }

    def _route_after_entry(state: AgentState) -> Literal["retrieve", "refuse"]:
        return "refuse" if state.get("route") == "refuse" else "retrieve"

    def _route_after_grading(state: AgentState) -> Literal["generate_answer", "rewrite_query", "refuse"]:
        if state.get("relevant_docs"):
            return "generate_answer"
        if int(state.get("rewrite_count", 0)) < 1:
            return "rewrite_query"
        return "refuse"

    def _route_after_generate(state: AgentState) -> Literal["refuse", "__end__"]:
        return "refuse" if state.get("refused") else "__end__"

    workflow = StateGraph(AgentState)
    workflow.add_node("route_query", route_query)
    workflow.add_node("retrieve", retrieve)
    workflow.add_node("grade_documents", grade_documents)
    workflow.add_node("rewrite_query", rewrite_query)
    workflow.add_node("generate_answer", generate_answer)
    workflow.add_node("refuse", refuse)

    workflow.add_edge(START, "route_query")
    workflow.add_conditional_edges("route_query", _route_after_entry)
    workflow.add_edge("retrieve", "grade_documents")
    workflow.add_conditional_edges("grade_documents", _route_after_grading)
    workflow.add_edge("rewrite_query", "retrieve")
    workflow.add_conditional_edges("generate_answer", _route_after_generate)
    workflow.add_edge("refuse", END)

    return workflow.compile()


@lru_cache(maxsize=1)
def get_agent_graph():
    """Return cached compiled LangGraph agent."""
    return build_agent_graph()


def get_graph_mermaid() -> str:
    """Return Mermaid diagram text for the compiled LangGraph workflow."""
    return get_agent_graph().get_graph().draw_mermaid()
