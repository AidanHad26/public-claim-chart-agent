from __future__ import annotations

from pathlib import Path

from .agents import CoordinatorAgent, SubAgentEventHandler, SubAgentOrchestrator, TraceEventHandler
from .models import ClaimChart, ClaimElement, ElementAnalysis, PatentContextSnippet, RetrievalHit
from .openai_api import analyze_claim_element
from .patent_context import build_context_map
from .parser import parse_patent, read_patent_text
from .skills import load_claim_charting_skill
from .vector_store import SQLiteVectorStore


def generate_production_chart(
    *,
    patent_path: Path,
    db_path: Path,
    target_standard: str,
    top_k: int = 8,
    chart_example_notes: str = "",
    max_sub_agents: int = 4,
    on_event: SubAgentEventHandler | None = None,
    on_trace: TraceEventHandler | None = None,
) -> ClaimChart:
    return generate_production_chart_from_text(
        patent_text=read_patent_text(patent_path),
        patent_context_text="",
        db_path=db_path,
        target_standard=target_standard,
        top_k=top_k,
        chart_example_notes=chart_example_notes,
        max_sub_agents=max_sub_agents,
        on_event=on_event,
        on_trace=on_trace,
    )


def generate_production_chart_from_text(
    *,
    patent_text: str,
    db_path: Path,
    target_standard: str,
    top_k: int = 8,
    chart_example_notes: str = "",
    max_sub_agents: int = 4,
    patent_context_text: str = "",
    on_event: SubAgentEventHandler | None = None,
    on_trace: TraceEventHandler | None = None,
) -> ClaimChart:
    _trace(on_trace, "pipeline.stage", stage="parse", status="running", detail="Parsing claim text")
    patent = parse_patent(patent_text)
    for element in patent.elements:
        _trace(on_trace, "element.discovered", element_label=element.element_label, text=element.text)
    _trace(on_trace, "pipeline.stage", stage="parse", status="completed")
    _trace(on_trace, "pipeline.stage", stage="scope", status="running", detail=f"Filter: {target_standard or 'All standards'}")
    _trace(on_trace, "pipeline.stage", stage="scope", status="completed")
    skill = load_claim_charting_skill()
    _trace(on_trace, "pipeline.stage", stage="context", status="running", detail="Selecting relevant patent context")
    context_source_text = patent_context_text.strip() or patent_text
    patent_context_by_element = build_context_map(context_source_text, patent, top_k=3)
    for element in patent.elements:
        _trace(
            on_trace,
            "patent_context.selected",
            element_label=element.element_label,
            snippets=[_context_trace(snippet) for snippet in patent_context_by_element.get(element.element_label, ())],
        )
    _trace(on_trace, "pipeline.stage", stage="context", status="completed")
    store = SQLiteVectorStore(db_path)
    try:
        if store.count() == 0:
            raise RuntimeError(
                f"No standard chunks found in {db_path}. Run claim_chart_agent.ingest before generating a chart."
            )
    finally:
        store.close()
    orchestrator = SubAgentOrchestrator(max_workers=max_sub_agents)
    analyses = orchestrator.run(
        patent.elements,
        lambda agent_id, element: _analyze_production_element(
            agent_id=agent_id,
            element=element,
            patent_abstract=patent.abstract,
            patent_context=patent_context_by_element.get(element.element_label, ()),
            db_path=db_path,
            target_standard=target_standard,
            top_k=top_k,
            chart_example_notes=chart_example_notes,
            skill_guidance=skill.system_guidance,
            retrieval_guidance=skill.retrieval_guidance,
            on_trace=on_trace,
        ),
        on_event=on_event,
        on_trace=on_trace,
    )
    _trace(on_trace, "pipeline.stage", stage="merge", status="running", detail="Coordinator merging rows")
    chart = CoordinatorAgent().build_chart(patent, target_standard, analyses)
    _trace(on_trace, "pipeline.stage", stage="merge", status="completed")
    return chart


def _analyze_production_element(
    *,
    agent_id: str = "",
    element: ClaimElement,
    patent_abstract: str,
    patent_context: tuple[PatentContextSnippet, ...],
    db_path: Path,
    target_standard: str,
    top_k: int,
    chart_example_notes: str,
    skill_guidance: str,
    retrieval_guidance: str,
    on_trace: TraceEventHandler | None = None,
) -> ElementAnalysis:
    _trace(
        on_trace,
        "subagent.tool",
        agent_id=agent_id,
        tool="context",
        status="completed",
        detail=f"{len(patent_context)} patent snippets",
    )
    _trace(
        on_trace,
        "subagent.patent_context",
        agent_id=agent_id,
        snippets=[_context_trace(snippet) for snippet in patent_context],
    )
    _trace(
        on_trace,
        "subagent.tool",
        agent_id=agent_id,
        tool="retrieve",
        status="running",
        detail=f"Vector search · top_k={top_k}",
    )
    _trace(
        on_trace,
        "subagent.thought",
        agent_id=agent_id,
        text=f"Searching standard passages for: {element.text[:90]}",
    )
    store = SQLiteVectorStore(db_path)
    try:
        hits = store.search(
            query=f"{patent_abstract}\n{element.text}\n{_context_query_text(patent_context)}\n{retrieval_guidance}".strip(),
            standard_filter=target_standard,
            top_k=top_k,
        )
    finally:
        store.close()
    _trace(
        on_trace,
        "subagent.retrieval",
        agent_id=agent_id,
        hits=[_hit_trace(hit) for hit in hits[:8]],
    )
    _trace(
        on_trace,
        "subagent.tool",
        agent_id=agent_id,
        tool="retrieve",
        status="completed",
        detail=f"{len(hits)} passages",
    )
    if hits:
        _trace(
            on_trace,
            "subagent.thought",
            agent_id=agent_id,
            text=f"Top hit: {hits[0].passage.standard} {hits[0].passage.section} - {hits[0].passage.title}",
        )
    _trace(
        on_trace,
        "subagent.tool",
        agent_id=agent_id,
        tool="analyze",
        status="running",
        detail="LLM grounding pass",
    )
    llm_result = analyze_claim_element(
        claim_element=element.text,
        patent_abstract=patent_abstract,
        patent_context_snippets=[_context_payload(snippet) for snippet in patent_context],
        passages=[_hit_payload(hit) for hit in hits],
        chart_example_notes=chart_example_notes,
        skill_guidance=skill_guidance,
    )
    _trace(on_trace, "subagent.tool", agent_id=agent_id, tool="analyze", status="completed")
    selected = _selected_hit(llm_result, hits)
    confidence = str(llm_result.get("confidence") or "low").lower()
    matched = bool(llm_result.get("matched", False))
    if not matched:
        confidence = "low"
    rationale = str(llm_result.get("analysis") or "")
    _trace(
        on_trace,
        "subagent.result",
        agent_id=agent_id,
        confidence=confidence if confidence in {"high", "medium", "low"} else "low",
        selected=_selected_trace(selected),
        rationale=rationale,
    )
    return ElementAnalysis(
        element=element,
        selected_hit=selected,
        rationale=rationale,
        confidence=confidence if confidence in {"high", "medium", "low"} else "low",
        needs_review=bool(llm_result.get("needs_attorney_review", True)),
        alternatives=tuple(hits[1:4]),
        patent_context=patent_context,
        quoted_evidence=str(llm_result.get("quoted_evidence") or ""),
        matched=matched,
    )


def _hit_payload(hit: RetrievalHit) -> dict[str, object]:
    return {
        "standard": hit.passage.standard,
        "section": hit.passage.section,
        "title": hit.passage.title,
        "text": hit.passage.text,
        "release": hit.passage.release,
        "page": hit.passage.page,
        "source_path": hit.passage.source_path,
        "retrieval_score": round(hit.score, 4),
    }


def _context_payload(snippet: PatentContextSnippet) -> dict[str, object]:
    return {
        "section": snippet.section,
        "title": snippet.title,
        "location": snippet.location,
        "text": snippet.text,
        "score": round(snippet.score, 4),
        "matched_terms": list(snippet.matched_terms[:12]),
    }


def _context_trace(snippet: PatentContextSnippet) -> dict[str, object]:
    return {
        "section": snippet.section,
        "title": snippet.title,
        "location": snippet.location,
        "score": round(snippet.score, 3),
        "matched_terms": list(snippet.matched_terms[:8]),
        "text": snippet.text[:360],
    }


def _context_query_text(snippets: tuple[PatentContextSnippet, ...]) -> str:
    return "\n".join(f"{snippet.section} {snippet.title}: {snippet.text}" for snippet in snippets)


def _trace(on_trace: TraceEventHandler | None, event_type: str, **payload: object) -> None:
    if on_trace:
        on_trace(event_type, payload)


def _hit_trace(hit: RetrievalHit) -> dict[str, object]:
    return {
        "standard": hit.passage.standard,
        "section": hit.passage.section,
        "title": hit.passage.title,
        "page": hit.passage.page,
        "score": round(hit.score, 3),
    }


def _selected_trace(hit: RetrievalHit | None) -> dict[str, object] | None:
    if hit is None:
        return None
    return {
        "standard": hit.passage.standard,
        "section": hit.passage.section,
        "title": hit.passage.title,
    }


def _selected_hit(llm_result: dict[str, object], hits: list[RetrievalHit]) -> RetrievalHit | None:
    if not hits or not llm_result.get("matched", False):
        return _cited_hit(llm_result, hits) or (hits[0] if hits else None)
    desired_section = str(llm_result.get("section") or "").lower()
    desired_standard = str(llm_result.get("standard") or "").lower()
    cited = _cited_hit(llm_result, hits)
    if cited:
        return cited
    for hit in hits:
        if desired_section and desired_section in hit.passage.section.lower():
            return hit
        if desired_standard and desired_standard in hit.passage.standard.lower():
            return hit
    return hits[0]


def _cited_hit(llm_result: dict[str, object], hits: list[RetrievalHit]) -> RetrievalHit | None:
    haystack = " ".join(
        [
            str(llm_result.get("quoted_evidence") or ""),
            str(llm_result.get("analysis") or ""),
            str(llm_result.get("section") or ""),
            str(llm_result.get("standard") or ""),
        ]
    ).lower()
    for hit in hits:
        standard = hit.passage.standard.lower()
        section = hit.passage.section.lower()
        title = hit.passage.title.lower()
        title_tail = title.split(" - ")[-1]
        if standard in haystack and section in haystack:
            return hit
        if title_tail and len(title_tail) > 6 and title_tail in haystack:
            return hit
    return None
