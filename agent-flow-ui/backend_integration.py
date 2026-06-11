"""
Backend integration for the new Live Agent Flow UI.

Drop this in alongside `app.py` and `agents.py`. It defines:

  1. A richer `AgentEvent` event shape that the frontend reducer consumes directly.
  2. `RichEventBus` — replaces the simple `on_event` callback with one that emits
     all the new event types (pipeline.stage, element.discovered, subagent.tool,
     subagent.thought, subagent.retrieval, subagent.result, subagent.state).
  3. Patches you apply inside `_run_generation_job` and the agents to emit them.
  4. Two HTTP endpoints to add to `DemoHandler`:
       GET  /jobs/<id>/events           — Server-Sent Events stream
       GET  /jobs/<id>/events.json      — polling fallback (events since cursor)

The frontend's reducer (see simulation.jsx::applyEvent) already consumes this
shape — all you need is to flip it from simulated events to real events.

----------------------------------------------------------------------
USAGE — minimum patch list
----------------------------------------------------------------------

(1) In `app.py`, replace the `events: list[dict]` field on GenerationJob with
    `events: list[AgentEvent]` from this module, and add a `cursor: int = 0`.

(2) In `_run_generation_job`, build a `RichEventBus(job_id)` and pass its
    `.handler()` to run_pipeline. Remove the old `_record_sub_agent_event`
    bridge — `RichEventBus` writes events directly to the job.

(3) In `agents.py::SubAgentOrchestrator.run`, in addition to the legacy
    `subagent.state` events you already emit, also emit:
        - `pipeline.stage('fanout', 'running')` before the loop
        - `element.discovered` for each element after parsing
        - `pipeline.stage('fanout', 'completed')` after as_completed loop
    See `instrumented_run()` below for a drop-in replacement.

(4) Inside `ClaimElementAgent.analyze` (or `_analyze_production_element`),
    call the bus's tool/thought/retrieval/result methods at the appropriate
    points. See `instrumented_analyze()` below.

(5) Add the two new routes to `DemoHandler.do_GET` (see `_serve_event_stream`
    and `_serve_events_since`).

(6) Render the new UI as the home page — point `/` to `RUN_HTML` instead of
    `render_home()`. The HTML imports tokens.css + d1-tree.css + d1-tree.jsx etc.
"""

from __future__ import annotations

import json
import threading
import time
import uuid
from dataclasses import dataclass, asdict, field
from typing import Any, Callable

# --------------------------------------------------------------------- events

@dataclass
class AgentEvent:
    type: str                          # "pipeline.stage" | "element.discovered" | "subagent.state"
                                       # | "subagent.tool" | "subagent.thought" | "subagent.retrieval" | "subagent.result"
    at: float                          # seconds since job start
    payload: dict[str, Any]            # type-specific fields

    def to_json(self) -> dict[str, Any]:
        out = {"type": self.type, "at": round(self.at, 3)}
        out.update(self.payload)
        return out


# --------------------------------------------------------------- event bus

class RichEventBus:
    """Threadsafe per-job event sink. All sub-agents share one bus instance."""

    def __init__(self, job_id: str, sink: Callable[[str, AgentEvent], None]) -> None:
        self.job_id = job_id
        self._sink = sink
        self._started_at = time.time()
        self._lock = threading.Lock()

    # ------ helpers -----------------------------------------------------
    def _emit(self, type_: str, **payload: Any) -> None:
        ev = AgentEvent(type=type_, at=time.time() - self._started_at, payload=payload)
        with self._lock:
            self._sink(self.job_id, ev)

    # ------ pipeline ----------------------------------------------------
    def pipeline(self, stage: str, status: str, detail: str = "") -> None:
        self._emit("pipeline.stage", stage=stage, status=status, detail=detail)

    def element_discovered(self, element_label: str, text: str) -> None:
        self._emit("element.discovered", element_label=element_label, text=text)

    # ------ sub-agent state machine ------------------------------------
    def subagent_state(self, agent_id: str, element_label: str, state: str) -> None:
        self._emit("subagent.state", agent_id=agent_id, element_label=element_label, state=state)

    def tool(self, agent_id: str, tool: str, status: str, detail: str = "") -> None:
        self._emit("subagent.tool", agent_id=agent_id, tool=tool, status=status, detail=detail)

    def thought(self, agent_id: str, text: str) -> None:
        self._emit("subagent.thought", agent_id=agent_id, text=text)

    def retrieval(self, agent_id: str, hits: list[dict[str, Any]]) -> None:
        self._emit("subagent.retrieval", agent_id=agent_id, hits=hits)

    def result(self, agent_id: str, *, confidence: str, selected: dict[str, Any] | None, rationale: str) -> None:
        self._emit("subagent.result", agent_id=agent_id, confidence=confidence,
                   selected=selected, rationale=rationale)

    # ------ adapter for the legacy SubAgentEvent handler ---------------
    def legacy_handler(self):
        """Plug into the existing `on_event: SubAgentEventHandler`."""
        def _handler(event):
            # event has .agent_id, .element_label, .state
            self.subagent_state(event.agent_id, event.element_label, event.state)
        return _handler


# --------------------------- patches to agents.py --------------------------
#
# Replace `SubAgentOrchestrator.run` with this version. The signature is
# identical except `bus` replaces `on_event`. (You can keep both — see the
# adapter below.)

def instrumented_orchestrator_run(self, elements, analyze_element, bus: RichEventBus):
    """Drop-in replacement for SubAgentOrchestrator.run that uses RichEventBus."""
    from concurrent.futures import ThreadPoolExecutor, as_completed

    if not elements:
        return []
    bus.pipeline("fanout", "running", detail=f"Spawning {len(elements)} sub-agents")
    for el in elements:
        bus.element_discovered(el.element_label, el.text)

    worker_count = min(self.max_workers, len(elements))
    analyses: list = []
    with ThreadPoolExecutor(max_workers=worker_count, thread_name_prefix="claim-element-agent") as executor:
        futures = {}
        for index, element in enumerate(elements, start=1):
            agent_id = f"element-agent-{index}"
            bus.subagent_state(agent_id, element.element_label, "queued")
            futures[executor.submit(_run_instrumented, agent_id, element, analyze_element, bus)] = element
        for future in as_completed(futures):
            element = futures[future]
            try:
                analyses.append(future.result())
            except Exception as exc:
                raise RuntimeError(f"Sub-agent for claim element {element.element_label} failed.") from exc
    bus.pipeline("fanout", "completed")
    return analyses


def _run_instrumented(agent_id: str, element, analyze_element, bus: RichEventBus):
    bus.subagent_state(agent_id, element.element_label, "running")
    try:
        # The instrumented analyze_element receives the bus + agent_id via closure.
        analysis = analyze_element(agent_id, element)
    except Exception:
        bus.subagent_state(agent_id, element.element_label, "failed")
        raise
    bus.subagent_state(agent_id, element.element_label, "completed")
    return analysis


# Replace the production analyze function. Add bus + agent_id args.

def instrumented_analyze_production(*, agent_id, element, patent_abstract, db_path, target_standard,
                                     top_k, chart_example_notes, skill_guidance, retrieval_guidance,
                                     bus: RichEventBus):
    """Calls retrieval and LLM, emitting tool/thought/retrieval/result events."""
    from .vector_store import SQLiteVectorStore
    from .openai_api import analyze_claim_element
    from .models import ElementAnalysis

    bus.tool(agent_id, "retrieve", "running", detail=f"Vector search · top_k={top_k}")
    bus.thought(agent_id, f"Searching corpus for: {element.text[:80]}")

    store = SQLiteVectorStore(db_path)
    try:
        hits = store.search(
            query=f"{patent_abstract}\n{element.text}\n{retrieval_guidance}".strip(),
            standard_filter=target_standard,
            top_k=top_k,
        )
    finally:
        store.close()

    bus.retrieval(agent_id, [
        {
            "standard": h.passage.standard,
            "section": h.passage.section,
            "title": h.passage.title,
            "score": round(h.score, 3),
        } for h in hits[:5]
    ])
    bus.tool(agent_id, "retrieve", "completed", detail=f"{len(hits)} hits")
    if hits:
        top = hits[0]
        bus.thought(agent_id, f"Top hit: {top.passage.standard} {top.passage.section} — {top.passage.title}")

    bus.tool(agent_id, "analyze", "running", detail="LLM grounding pass")
    llm_result = analyze_claim_element(
        claim_element=element.text,
        patent_abstract=patent_abstract,
        passages=[{
            "standard": h.passage.standard, "section": h.passage.section,
            "title": h.passage.title, "text": h.passage.text,
            "retrieval_score": round(h.score, 4),
        } for h in hits],
        chart_example_notes=chart_example_notes,
        skill_guidance=skill_guidance,
    )
    bus.tool(agent_id, "analyze", "completed")

    confidence = str(llm_result.get("confidence") or "low").lower()
    if confidence not in {"high", "medium", "low"}:
        confidence = "low"
    selected_payload = None
    if llm_result.get("matched") and hits:
        first = hits[0]
        selected_payload = {
            "standard": first.passage.standard,
            "section": first.passage.section,
            "title": first.passage.title,
        }
    rationale = str(llm_result.get("analysis") or "")
    bus.result(agent_id, confidence=confidence, selected=selected_payload, rationale=rationale)

    # Build and return the ElementAnalysis (same as production._analyze_production_element).
    from .production import _selected_hit
    selected = _selected_hit(llm_result, hits)
    return ElementAnalysis(
        element=element,
        selected_hit=selected,
        rationale=rationale,
        confidence=confidence,
        needs_review=bool(llm_result.get("needs_attorney_review", True)),
        alternatives=tuple(hits[1:4]),
        quoted_evidence=str(llm_result.get("quoted_evidence") or ""),
        matched=bool(llm_result.get("matched", False)),
    )


# ------------------------ patches to app.py: GenerationJob ----------------
#
# Replace the GenerationJob dataclass with this version. The frontend will
# poll /jobs/<id>/events.json?cursor=N to get only events newer than `cursor`.

@dataclass
class RichGenerationJob:
    job_id: str
    status: str = "queued"
    error: str = ""
    docx_name: str = ""
    result_html: str = ""
    created_at: float = field(default_factory=time.time)
    updated_at: float = field(default_factory=time.time)
    events: list[AgentEvent] = field(default_factory=list)


JOBS: dict[str, RichGenerationJob] = {}
JOBS_LOCK = threading.Lock()


def push_event(job_id: str, event: AgentEvent) -> None:
    with JOBS_LOCK:
        job = JOBS.get(job_id)
        if job is None:
            return
        job.events.append(event)
        job.updated_at = time.time()


# ----------------------- patches to app.py: _run_generation_job -----------

def run_generation_job(job_id: str, patent_text: str, standard: str) -> None:
    """Replace the original `_run_generation_job` with this."""
    from .agents import ClaimChartPipeline
    from .corpus import load_corpus
    from .retrieval import HybridRetriever
    from .exporters import write_docx
    from .openai_api import has_api_key
    # ... import the rest as needed

    bus = RichEventBus(job_id, sink=push_event)

    try:
        with JOBS_LOCK:
            JOBS[job_id].status = "running"

        bus.pipeline("parse", "running", detail="Parsing claim text")
        # parse here (or let ClaimChartPipeline.run do it; emit the events
        # before/after that call)
        bus.pipeline("parse", "completed")

        bus.pipeline("scope", "running", detail=f"Filter: {standard or 'all'}")
        bus.pipeline("scope", "completed")

        # Run pipeline. The instrumented orchestrator + analyze emit the rest.
        # Use the full instrumented stack:
        chart = run_pipeline_instrumented(patent_text, standard, bus)

        bus.pipeline("merge", "running", detail="Coordinator merging element rows")
        bus.pipeline("merge", "completed")

        bus.pipeline("export", "running", detail="Writing DOCX")
        slug = f"claim-chart-{int(time.time())}"
        from pathlib import Path
        OUTPUT_DIR = Path(__file__).resolve().parents[2] / "outputs"
        OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
        docx_path = OUTPUT_DIR / f"{slug}.docx"
        write_docx(chart, docx_path)
        bus.pipeline("export", "completed", detail="Chart ready")

        with JOBS_LOCK:
            JOBS[job_id].status = "completed"
            JOBS[job_id].docx_name = docx_path.name
            # JOBS[job_id].result_html = render_result(chart, docx_path.name)
    except Exception as exc:
        with JOBS_LOCK:
            JOBS[job_id].status = "failed"
            JOBS[job_id].error = str(exc)


def run_pipeline_instrumented(patent_text: str, standard: str, bus: RichEventBus):
    """Mirror of run_pipeline() that wires the bus through to the orchestrator."""
    # Wire up your retriever + agents the same way run_pipeline does, but call
    # `instrumented_orchestrator_run` and `instrumented_analyze_production` instead.
    raise NotImplementedError(
        "Copy the body of app.run_pipeline() and swap the orchestrator + analyze calls "
        "for the instrumented variants in this module."
    )


# ----------------------- HTTP endpoints to add to DemoHandler -------------
#
# Add these methods. Server-Sent Events lets the frontend `new EventSource(...)`
# directly, so no polling needed. The polling fallback is just JSON.

def serve_events_since(handler, job_id: str, query: dict):
    """GET /jobs/<id>/events.json?cursor=N — JSON polling fallback."""
    cursor = int(query.get("cursor", ["0"])[0])
    with JOBS_LOCK:
        job = JOBS.get(job_id)
        if job is None:
            handler.send_error(404)
            return
        events = job.events[cursor:]
        payload = {
            "cursor": len(job.events),
            "status": job.status,
            "events": [e.to_json() for e in events],
            "docx_name": job.docx_name,
            "error": job.error,
        }
    body = json.dumps(payload).encode("utf-8")
    handler.send_response(200)
    handler.send_header("Content-Type", "application/json")
    handler.send_header("Content-Length", str(len(body)))
    handler.end_headers()
    handler.wfile.write(body)


def serve_event_stream(handler, job_id: str):
    """GET /jobs/<id>/events — SSE. Streams events as they arrive until job ends."""
    handler.send_response(200)
    handler.send_header("Content-Type", "text/event-stream")
    handler.send_header("Cache-Control", "no-cache")
    handler.send_header("Connection", "keep-alive")
    handler.end_headers()
    cursor = 0
    while True:
        with JOBS_LOCK:
            job = JOBS.get(job_id)
            if job is None:
                return
            new_events = job.events[cursor:]
            cursor = len(job.events)
            terminal = job.status in {"completed", "failed"}
        for ev in new_events:
            data = json.dumps(ev.to_json())
            try:
                handler.wfile.write(f"data: {data}\n\n".encode("utf-8"))
                handler.wfile.flush()
            except (BrokenPipeError, ConnectionResetError):
                return
        if terminal and cursor >= len(JOBS[job_id].events):
            try:
                handler.wfile.write(b"event: done\ndata: {}\n\n")
                handler.wfile.flush()
            except Exception:
                pass
            return
        time.sleep(0.2)


# ----------------------- Frontend wiring (in your run.html) ---------------
#
# Replace `useSimulatedRun` with `useLiveRun(jobId)`:
#
#   function useLiveRun(jobId) {
#     const [tick, setTick] = React.useState(0);
#     const eventsRef = React.useRef([]);
#     React.useEffect(() => {
#       if (!jobId) return;
#       const src = new EventSource(`/jobs/${jobId}/events`);
#       src.onmessage = (e) => {
#         const data = JSON.parse(e.data);
#         eventsRef.current.push(data);
#         setTick(t => t + 1);
#       };
#       src.addEventListener("done", () => src.close());
#       return () => src.close();
#     }, [jobId]);
#     const state = React.useMemo(
#       () => reduceState(eventsRef.current),  // re-use the same reducer from simulation.jsx
#       [tick]
#     );
#     return { events: eventsRef.current, state };
#   }
#
# That's the entire migration — `reduceState` is identical because the
# wire-format is identical to what the simulator produces.
