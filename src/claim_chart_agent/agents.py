from __future__ import annotations

from collections.abc import Callable, Sequence
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass

from .models import ClaimChart, ClaimElement, ElementAnalysis, ParsedPatent, PatentContextSnippet, RetrievalHit
from .patent_context import build_context_map
from .retrieval import HybridRetriever
from .text import top_terms


@dataclass(frozen=True)
class SubAgentEvent:
    agent_id: str
    element_label: str
    state: str


SubAgentEventHandler = Callable[[SubAgentEvent], None]
TraceEventHandler = Callable[[str, dict[str, object]], None]


class ClaimDecomposer:
    def parse(self, patent_text: str) -> ParsedPatent:
        from .parser import parse_patent

        return parse_patent(patent_text)


class ClaimElementAgent:
    def __init__(self, retriever: HybridRetriever, top_k: int = 5) -> None:
        self.retriever = retriever
        self.top_k = top_k

    def analyze(
        self,
        element: ClaimElement,
        abstract: str,
        patent_context: tuple[PatentContextSnippet, ...] = (),
        agent_id: str = "",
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
            detail=f"Hybrid retrieval · top_k={self.top_k}",
        )
        _trace(
            on_trace,
            "subagent.thought",
            agent_id=agent_id,
            text=f"Searching local corpus for: {element.text[:90]}",
        )
        hits = self.retriever.search(
            "\n".join([element.text, _context_query_text(patent_context)]).strip(),
            abstract=abstract,
            top_k=self.top_k,
        )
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
        selected = hits[0] if hits else None
        if selected:
            _trace(
                on_trace,
                "subagent.thought",
                agent_id=agent_id,
                text=(
                    f"Top candidate is {selected.passage.standard} "
                    f"{selected.passage.section}: {selected.passage.title}"
                ),
            )
        _trace(
            on_trace,
            "subagent.tool",
            agent_id=agent_id,
            tool="analyze",
            status="running",
            detail="Grounding pass",
        )
        confidence = _confidence(selected)
        needs_review = confidence != "high"
        rationale = _rationale(element, selected)
        alternatives = tuple(hits[1:3]) if len(hits) > 1 else ()
        analysis = ElementAnalysis(
            element=element,
            selected_hit=selected,
            rationale=rationale,
            confidence=confidence,
            needs_review=needs_review,
            alternatives=alternatives,
            patent_context=patent_context,
        )
        _trace(on_trace, "subagent.tool", agent_id=agent_id, tool="analyze", status="completed")
        _trace(
            on_trace,
            "subagent.result",
            agent_id=agent_id,
            confidence=confidence,
            selected=_selected_trace(selected),
            rationale=rationale,
        )
        return analysis


class CoordinatorAgent:
    def build_chart(self, patent: ParsedPatent, target_standard: str, analyses: list[ElementAnalysis]) -> ClaimChart:
        ordered = tuple(sorted(analyses, key=lambda item: _element_sort_key(item.element.element_label)))
        return ClaimChart(patent=patent, target_standard=target_standard, analyses=ordered)


class SubAgentOrchestrator:
    def __init__(self, max_workers: int = 4) -> None:
        self.max_workers = max(1, max_workers)

    def run(
        self,
        elements: Sequence[ClaimElement],
        analyze_element: Callable[[str, ClaimElement], ElementAnalysis],
        on_event: SubAgentEventHandler | None = None,
        on_trace: TraceEventHandler | None = None,
    ) -> list[ElementAnalysis]:
        if not elements:
            return []
        _trace(
            on_trace,
            "pipeline.stage",
            stage="fanout",
            status="running",
            detail=f"Spawning {len(elements)} element sub-agents",
        )
        worker_count = min(self.max_workers, len(elements))
        analyses: list[ElementAnalysis] = []
        with ThreadPoolExecutor(max_workers=worker_count, thread_name_prefix="claim-element-agent") as executor:
            futures = {}
            for index, element in enumerate(elements, start=1):
                agent_id = f"element-agent-{index}"
                _emit(on_event, agent_id, element.element_label, "queued")
                _trace(
                    on_trace,
                    "subagent.state",
                    agent_id=agent_id,
                    element_label=element.element_label,
                    state="queued",
                )
                futures[
                    executor.submit(_run_sub_agent, agent_id, element, analyze_element, on_event, on_trace)
                ] = element
            for future in as_completed(futures):
                element = futures[future]
                try:
                    analyses.append(future.result())
                except Exception as exc:
                    raise RuntimeError(f"Sub-agent for claim element {element.element_label} failed.") from exc
        _trace(on_trace, "pipeline.stage", stage="fanout", status="completed")
        return analyses


class ClaimChartPipeline:
    def __init__(
        self,
        retriever: HybridRetriever,
        target_standard: str,
        top_k: int = 5,
        max_sub_agents: int = 4,
    ) -> None:
        self.decomposer = ClaimDecomposer()
        self.retriever = retriever
        self.top_k = top_k
        self.coordinator = CoordinatorAgent()
        self.orchestrator = SubAgentOrchestrator(max_workers=max_sub_agents)
        self.target_standard = target_standard

    def run(
        self,
        patent_text: str,
        patent_context_text: str = "",
        on_event: SubAgentEventHandler | None = None,
        on_trace: TraceEventHandler | None = None,
    ) -> ClaimChart:
        _trace(on_trace, "pipeline.stage", stage="parse", status="running", detail="Parsing claim text")
        patent = self.decomposer.parse(patent_text)
        for element in patent.elements:
            _trace(
                on_trace,
                "element.discovered",
                element_label=element.element_label,
                text=element.text,
            )
        _trace(on_trace, "pipeline.stage", stage="parse", status="completed")
        _trace(on_trace, "pipeline.stage", stage="scope", status="running", detail=f"Filter: {self.target_standard or 'All standards'}")
        _trace(on_trace, "pipeline.stage", stage="scope", status="completed")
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
        analyses = self.orchestrator.run(
            patent.elements,
            lambda agent_id, element: ClaimElementAgent(self.retriever, top_k=self.top_k).analyze(
                element,
                abstract=patent.abstract,
                patent_context=patent_context_by_element.get(element.element_label, ()),
                agent_id=agent_id,
                on_trace=on_trace,
            ),
            on_event=on_event,
            on_trace=on_trace,
        )
        _trace(on_trace, "pipeline.stage", stage="merge", status="running", detail="Coordinator merging rows")
        chart = self.coordinator.build_chart(patent, self.target_standard, analyses)
        _trace(on_trace, "pipeline.stage", stage="merge", status="completed")
        return chart


def _confidence(hit: RetrievalHit | None) -> str:
    if hit is None:
        return "low"
    if hit.score >= 0.23 and len(hit.matched_terms) >= 3:
        return "high"
    if hit.score >= 0.13 and len(hit.matched_terms) >= 2:
        return "medium"
    return "low"


def _rationale(element: ClaimElement, hit: RetrievalHit | None) -> str:
    if hit is None:
        return "No standard passage was retrieved for this element."
    matched = ", ".join(hit.matched_terms[:8]) or ", ".join(top_terms(element.text, limit=4))
    return (
        f"Selected {hit.passage.standard} section {hit.passage.section} because it shares "
        f"the strongest retrieval signal for: {matched}."
    )


def _run_sub_agent(
    agent_id: str,
    element: ClaimElement,
    analyze_element: Callable[[str, ClaimElement], ElementAnalysis],
    on_event: SubAgentEventHandler | None,
    on_trace: TraceEventHandler | None,
) -> ElementAnalysis:
    _emit(on_event, agent_id, element.element_label, "running")
    _trace(on_trace, "subagent.state", agent_id=agent_id, element_label=element.element_label, state="running")
    try:
        analysis = analyze_element(agent_id, element)
    except Exception:
        _emit(on_event, agent_id, element.element_label, "failed")
        _trace(on_trace, "subagent.state", agent_id=agent_id, element_label=element.element_label, state="failed")
        raise
    _emit(on_event, agent_id, element.element_label, "completed")
    _trace(on_trace, "subagent.state", agent_id=agent_id, element_label=element.element_label, state="completed")
    return analysis


def _emit(
    on_event: SubAgentEventHandler | None,
    agent_id: str,
    element_label: str,
    state: str,
) -> None:
    if on_event:
        on_event(SubAgentEvent(agent_id=agent_id, element_label=element_label, state=state))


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


def _selected_trace(hit: RetrievalHit | None) -> dict[str, object] | None:
    if hit is None:
        return None
    return {
        "standard": hit.passage.standard,
        "section": hit.passage.section,
        "title": hit.passage.title,
    }


def _element_sort_key(label: str) -> tuple[int, int]:
    try:
        claim, element = label.split(".", 1)
        return int(claim), int(element)
    except ValueError:
        return 0, 0
