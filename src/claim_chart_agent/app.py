from __future__ import annotations

import json
import html
import mimetypes
import time
import argparse
import threading
import uuid
from dataclasses import dataclass, field
from email import policy
from email.parser import BytesParser
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from io import BytesIO
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from .agents import ClaimChartPipeline, SubAgentEvent
from .corpus import load_corpus
from .evidence_format import evidence_block_for_hit
from .exporters import chart_to_html, write_docx
from .openai_api import has_api_key
from .production import generate_production_chart_from_text
from .retrieval import HybridRetriever


ROOT = Path(__file__).resolve().parents[2]
CORPUS_PATH = ROOT / "data" / "3gpp_lte_sample.jsonl"
VECTOR_DB_PATH = ROOT / "data" / "claim_chart_vectors.sqlite3"
EXAMPLE_PATENT = ROOT / "data" / "example-patents" / "patent-claims-a.txt"
OUTPUT_DIR = ROOT / "outputs"
SAMPLE_PATENT = ROOT / "samples" / "lte_scheduling_patent.txt"
STANDARD_OPTIONS = (
    ("", "All standards"),
    ("36.211", "36.211"),
    ("36.212", "36.212"),
    ("36.331", "36.331"),
    ("36.201", "36.201"),
    ("36.213", "36.213"),
    ("38.211", "38.211"),
    ("38.213", "38.213"),
)
SAMPLE_CORPUS_STANDARDS = {"36.213", "36.331", "3GPP TS 36.321", ""}


@dataclass
class GenerationJob:
    job_id: str
    status: str = "queued"
    title: str = "Generation queued"
    detail: str = "Waiting for the chart workflow to start."
    stage: int = 0
    created_at: float = field(default_factory=time.time)
    updated_at: float = field(default_factory=time.time)
    events: list[dict[str, object]] = field(default_factory=list)
    total_sub_agents: int = 0
    completed_sub_agents: int = 0
    docx_name: str = ""
    result_html: str = ""
    error: str = ""


JOBS: dict[str, GenerationJob] = {}
JOBS_LOCK = threading.Lock()


class DemoHandler(BaseHTTPRequestHandler):
    server_version = "ClaimChartAgent/0.1"

    def do_GET(self) -> None:
        parsed = urlparse(self.path)
        if parsed.path == "/":
            self._send_html(render_home())
            return
        if parsed.path.startswith("/outputs/"):
            self._serve_output(parsed.path)
            return
        if parsed.path.startswith("/jobs/"):
            self._serve_job(parsed.path, parsed.query)
            return
        self.send_error(HTTPStatus.NOT_FOUND)

    def do_POST(self) -> None:
        parsed = urlparse(self.path)
        if parsed.path != "/generate":
            self.send_error(HTTPStatus.NOT_FOUND)
            return

        length = int(self.headers.get("Content-Length", "0"))
        body = self.rfile.read(length)
        try:
            claim_text, patent_context_text, standard, async_requested = _parse_generate_request(self.headers, body)
        except Exception as exc:  # noqa: BLE001 - surface upload/PDF errors in the demo UI.
            self._send_html(render_home(error=str(exc)), status=HTTPStatus.BAD_REQUEST)
            return
        if not claim_text:
            claim_text = _sample_patent_text()

        wants_json = "application/json" in self.headers.get("Accept", "")
        if wants_json or async_requested:
            job_id = start_generation_job(claim_text, patent_context_text, standard)
            self._send_json(
                {
                    "job_id": job_id,
                    "status_url": f"/jobs/{job_id}",
                    "events_url": f"/jobs/{job_id}/events",
                    "events_poll_url": f"/jobs/{job_id}/events.json",
                    "result_url": f"/jobs/{job_id}/result",
                },
                status=HTTPStatus.ACCEPTED,
            )
            return

        try:
            chart = run_pipeline(claim_text, standard, patent_context_text=patent_context_text)
        except Exception as exc:  # noqa: BLE001 - display errors for a classroom demo.
            self._send_html(render_home(error=str(exc), patent_text=claim_text, standard=standard))
            return

        slug = f"claim-chart-{int(time.time())}"
        OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
        docx_path = OUTPUT_DIR / f"{slug}.docx"
        write_docx(chart, docx_path)

        result_html = render_result(chart, docx_path.name)
        self._send_html(result_html)

    def log_message(self, format: str, *args: object) -> None:
        print(f"{self.address_string()} - {format % args}")

    def _send_html(self, body: str, status: HTTPStatus = HTTPStatus.OK) -> None:
        payload = body.encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def _send_json(self, body: dict[str, object], status: HTTPStatus = HTTPStatus.OK) -> None:
        payload = json.dumps(body).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def _serve_output(self, request_path: str) -> None:
        name = Path(request_path).name
        path = OUTPUT_DIR / name
        if not path.exists() or not path.is_file():
            self.send_error(HTTPStatus.NOT_FOUND)
            return
        content_type = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
        payload = path.read_bytes()
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Disposition", f'attachment; filename="{path.name}"')
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def _serve_job(self, request_path: str, query: str = "") -> None:
        parts = request_path.strip("/").split("/")
        if len(parts) not in {2, 3} or parts[0] != "jobs":
            self.send_error(HTTPStatus.NOT_FOUND)
            return
        job_id = parts[1]
        if len(parts) == 3 and parts[2] == "result":
            job = get_job(job_id)
            if job is None:
                self.send_error(HTTPStatus.NOT_FOUND)
                return
            if job.status == "failed":
                self._send_html(render_home(error=job.error), status=HTTPStatus.INTERNAL_SERVER_ERROR)
                return
            if job.status != "completed" or not job.result_html:
                self._send_html("<!doctype html><title>Chart still running</title><p>Chart generation is still running.</p>", status=HTTPStatus.ACCEPTED)
                return
            self._send_html(job.result_html)
            return
        if len(parts) == 3 and parts[2] == "events.json":
            self._serve_events_since(job_id, query)
            return
        if len(parts) == 3 and parts[2] == "events":
            self._serve_event_stream(job_id)
            return
        if len(parts) == 2:
            payload = job_payload(job_id)
            if payload is None:
                self.send_error(HTTPStatus.NOT_FOUND)
                return
            self._send_json(payload)
            return
        self.send_error(HTTPStatus.NOT_FOUND)

    def _serve_events_since(self, job_id: str, query: str = "") -> None:
        cursor = int(parse_qs(query).get("cursor", ["0"])[0] or "0")
        with JOBS_LOCK:
            job = JOBS.get(job_id)
            if job is None:
                self.send_error(HTTPStatus.NOT_FOUND)
                return
            events = job.events[cursor:]
            payload = {
                "cursor": len(job.events),
                "status": job.status,
                "events": events,
                "result_url": f"/jobs/{job.job_id}/result" if job.status == "completed" else "",
                "docx_name": job.docx_name,
                "error": job.error,
            }
        self._send_json(payload)

    def _serve_event_stream(self, job_id: str) -> None:
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("Connection", "keep-alive")
        self.end_headers()
        cursor = 0
        while True:
            with JOBS_LOCK:
                job = JOBS.get(job_id)
                if job is None:
                    return
                events = job.events[cursor:]
                cursor = len(job.events)
                terminal = job.status in {"completed", "failed"}
                result_url = f"/jobs/{job.job_id}/result" if job.status == "completed" else ""
                error = job.error
            for event in events:
                try:
                    self.wfile.write(f"data: {json.dumps(event)}\n\n".encode("utf-8"))
                    self.wfile.flush()
                except (BrokenPipeError, ConnectionResetError):
                    return
            if terminal:
                payload = json.dumps({"status": job.status, "result_url": result_url, "error": error})
                try:
                    self.wfile.write(f"event: done\ndata: {payload}\n\n".encode("utf-8"))
                    self.wfile.flush()
                except (BrokenPipeError, ConnectionResetError):
                    pass
                return
            time.sleep(0.2)


def start_generation_job(claim_text: str, patent_context_text: str, standard: str) -> str:
    job_id = uuid.uuid4().hex
    with JOBS_LOCK:
        JOBS[job_id] = GenerationJob(job_id=job_id)
    thread = threading.Thread(
        target=_run_generation_job,
        args=(job_id, claim_text, patent_context_text, standard),
        name=f"claim-chart-job-{job_id[:8]}",
        daemon=True,
    )
    thread.start()
    return job_id


def get_job(job_id: str) -> GenerationJob | None:
    with JOBS_LOCK:
        return JOBS.get(job_id)


def job_payload(job_id: str) -> dict[str, object] | None:
    with JOBS_LOCK:
        job = JOBS.get(job_id)
        if job is None:
            return None
        return {
            "job_id": job.job_id,
            "status": job.status,
            "title": job.title,
            "detail": job.detail,
            "stage": job.stage,
            "events": list(job.events[-40:]),
            "total_sub_agents": job.total_sub_agents,
            "completed_sub_agents": job.completed_sub_agents,
            "result_url": f"/jobs/{job.job_id}/result" if job.status == "completed" else "",
            "docx_name": job.docx_name,
            "error": job.error,
        }


def _run_generation_job(job_id: str, claim_text: str, patent_context_text: str, standard: str) -> None:
    try:
        _update_job(
            job_id,
            status="running",
            title="Claim decomposer running",
            detail="Parsing the pasted text into claim elements.",
            stage=1,
        )

        def on_trace(event_type: str, payload: dict[str, object]) -> None:
            _record_trace_event(job_id, event_type, payload)

        chart = run_pipeline(claim_text, standard, patent_context_text=patent_context_text, on_trace=on_trace)
        _record_trace_event(
            job_id,
            "pipeline.stage",
            {"stage": "export", "status": "running", "detail": "Writing DOCX"},
        )
        slug = f"claim-chart-{int(time.time())}"
        OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
        docx_path = OUTPUT_DIR / f"{slug}.docx"
        write_docx(chart, docx_path)
        result_html = render_result(chart, docx_path.name)
        _record_trace_event(
            job_id,
            "pipeline.stage",
            {"stage": "export", "status": "completed", "detail": "Chart ready"},
        )
        _update_job(
            job_id,
            status="completed",
            title="Chart ready",
            detail="DOCX generation complete.",
            stage=6,
            docx_name=docx_path.name,
            result_html=result_html,
        )
    except Exception as exc:  # noqa: BLE001 - demo jobs should report failures to the browser.
        _update_job(
            job_id,
            status="failed",
            title="Generation failed",
            detail=str(exc),
            error=str(exc),
        )


def _record_trace_event(job_id: str, event_type: str, payload: dict[str, object]) -> None:
    with JOBS_LOCK:
        job = JOBS.get(job_id)
        if job is None:
            return
        event = {"type": event_type, "at": round(time.time() - job.created_at, 3), **payload}
        job.events.append(event)
        job.updated_at = time.time()
        if event_type == "pipeline.stage":
            stage = str(payload.get("stage") or "")
            status = str(payload.get("status") or "")
            detail = str(payload.get("detail") or "")
            stage_titles = {
                "parse": "Claim decomposer running",
                "scope": "Coordinator applying standard scope",
                "context": "Patent context agent running",
                "fanout": "Element sub-agents running",
                "merge": "Coordinator merging rows",
                "export": "DOCX builder writing output",
            }
            stage_indexes = {"parse": 1, "scope": 2, "context": 3, "fanout": 4, "merge": 5, "export": 6}
            job.title = stage_titles.get(stage, job.title)
            job.detail = detail or job.detail
            job.stage = stage_indexes.get(stage, job.stage)
            if stage == "export" and status == "completed":
                job.title = "Chart ready"
                job.detail = detail or "DOCX generation complete."
        elif event_type == "subagent.state":
            state = str(payload.get("state") or "")
            if state == "queued":
                job.total_sub_agents += 1
            elif state == "completed":
                job.completed_sub_agents += 1


def _record_sub_agent_event(job_id: str, event: SubAgentEvent) -> None:
    state_titles = {
        "queued": "Sub-agents queued",
        "running": "Element sub-agent running",
        "completed": "Element sub-agent completed",
        "failed": "Element sub-agent failed",
    }
    stage = 2 if event.state == "queued" else 3
    if event.state == "completed":
        stage = 4
    if event.state == "failed":
        stage = 4
    with JOBS_LOCK:
        job = JOBS.get(job_id)
        if job is None:
            return
        if event.state == "queued":
            job.total_sub_agents += 1
        elif event.state == "completed":
            job.completed_sub_agents += 1
        job.status = "running" if event.state != "failed" else "failed"
        job.title = state_titles.get(event.state, "Sub-agent update")
        progress = ""
        if job.total_sub_agents:
            progress = f" ({job.completed_sub_agents}/{job.total_sub_agents} completed)"
        job.detail = f"{event.agent_id} {event.state} for claim element {event.element_label}{progress}."
        job.stage = max(job.stage, stage)
        job.updated_at = time.time()
        job.events.append(
            {
                "agent_id": event.agent_id,
                "element_label": event.element_label,
                "state": event.state,
                "at": round(job.updated_at - job.created_at, 1),
            }
        )


def _update_job(
    job_id: str,
    *,
    status: str | None = None,
    title: str | None = None,
    detail: str | None = None,
    stage: int | None = None,
    docx_name: str | None = None,
    result_html: str | None = None,
    error: str | None = None,
) -> None:
    with JOBS_LOCK:
        job = JOBS.get(job_id)
        if job is None:
            return
        if status is not None:
            job.status = status
        if title is not None:
            job.title = title
        if detail is not None:
            job.detail = detail
        if stage is not None:
            job.stage = stage
        if docx_name is not None:
            job.docx_name = docx_name
        if result_html is not None:
            job.result_html = result_html
        if error is not None:
            job.error = error
        job.updated_at = time.time()


def _parse_generate_request(headers, body: bytes) -> tuple[str, str, str, bool]:
    content_type = headers.get("Content-Type", "")
    if content_type.lower().startswith("multipart/form-data"):
        fields, files = _parse_multipart_form(content_type, body)
        standard = _normalize_standards(fields.get("standard", []))
        async_requested = _first_field(fields, "async") == "1"
        claim_text = _first_field(fields, "patent_text").strip()
        patent_context_text = ""
        pdf_bytes = files.get("patent_pdf", b"")
        if pdf_bytes:
            patent_context_text = _extract_uploaded_pdf_text(pdf_bytes).strip()
        return claim_text, patent_context_text, standard, async_requested

    form = parse_qs(body.decode("utf-8", errors="replace"))
    claim_text = form.get("patent_text", [""])[0].strip()
    standard = _normalize_standards(form.get("standard", []))
    async_requested = form.get("async", [""])[0] == "1"
    return claim_text, "", standard, async_requested


def _parse_multipart_form(content_type: str, body: bytes) -> tuple[dict[str, list[str]], dict[str, bytes]]:
    raw = (
        f"Content-Type: {content_type}\r\n"
        "MIME-Version: 1.0\r\n\r\n"
    ).encode("utf-8") + body
    message = BytesParser(policy=policy.default).parsebytes(raw)
    fields: dict[str, list[str]] = {}
    files: dict[str, bytes] = {}
    for part in message.iter_parts():
        name = part.get_param("name", header="content-disposition")
        if not name:
            continue
        filename = part.get_filename()
        payload = part.get_payload(decode=True) or b""
        if filename:
            if payload:
                files[name] = payload
        else:
            charset = part.get_content_charset() or "utf-8"
            fields.setdefault(name, []).append(payload.decode(charset, errors="replace"))
    return fields, files


def _first_field(fields: dict[str, list[str]], name: str) -> str:
    values = fields.get(name, [])
    return values[0] if values else ""


def _extract_uploaded_pdf_text(pdf_bytes: bytes) -> str:
    try:
        from pypdf import PdfReader  # type: ignore
    except ImportError as exc:
        raise RuntimeError("PDF upload requires pypdf. Install requirements first: python3 -m pip install -r requirements.txt") from exc

    reader = PdfReader(BytesIO(pdf_bytes))
    text = "\n".join(page.extract_text() or "" for page in reader.pages)
    if not text.strip():
        raise ValueError("The uploaded PDF did not contain extractable text.")
    return text


def render_result(chart, docx_name: str) -> str:
    result_html = chart_to_html(chart).replace(
        "<section>",
        f"""<div class="actions">
      <a href="/outputs/{html.escape(docx_name)}">Download DOCX</a>
      <a href="/">New Chart</a>
    </div>
    <section>""",
        1,
    )
    if not chart.target_standard:
        result_html = result_html.replace("Target standard: </p>", "Target standard: All standards</p>", 1)
    result_html = result_html.replace(
        "</style>",
        f"{RESULT_CSS}\n  </style>",
        1,
    )
    alternatives = render_alternatives(chart)
    if alternatives:
        result_html = result_html.replace("</main>", f"{alternatives}\n  </main>", 1)
    return result_html


def run_pipeline(claim_text: str, standard: str, patent_context_text: str = "", on_event=None, on_trace=None):
    if VECTOR_DB_PATH.exists() and has_api_key():
        return generate_production_chart_from_text(
            patent_text=claim_text,
            patent_context_text=patent_context_text,
            db_path=VECTOR_DB_PATH,
            target_standard=standard,
            top_k=8,
            on_event=on_event,
            on_trace=on_trace,
        )
    selected_standards = _selected_standard_values(standard)
    if any(value not in SAMPLE_CORPUS_STANDARDS for value in selected_standards):
        raise RuntimeError(
            "Production standards retrieval is not ready. Run ingestion with OPENAI_API_KEY set: "
            "PYTHONPATH=src .venv/bin/python -m claim_chart_agent.ingest --standards-dir data/standards"
        )
    corpus = load_corpus(CORPUS_PATH, target_standard=standard or None)
    pipeline = ClaimChartPipeline(
        retriever=HybridRetriever(corpus),
        target_standard=standard,
        top_k=8,
    )
    return pipeline.run(claim_text, patent_context_text=patent_context_text, on_event=on_event, on_trace=on_trace)


def render_home(error: str = "", patent_text: str = "", standard: str = "") -> str:
    sample = patent_text or _sample_patent_text()
    selected_standards = set(_selected_standard_values(standard))
    error_html = f"<div class=\"notice error\">{html.escape(error)}</div>" if error else ""
    standard_controls = "\n".join(
        f'            <label class="standard-check" for="standard-{html.escape(value or "all").replace(".", "-")}">'
        f'<input id="standard-{html.escape(value or "all").replace(".", "-")}" name="standard" type="checkbox" '
        f'value="{html.escape(value)}"'
        f'{" checked" if value in selected_standards or (not selected_standards and value == "") else ""}>'
        f'<span>{html.escape(label)}</span></label>'
        for value, label in STANDARD_OPTIONS
    )
    mode = "Production RAG + LLM" if VECTOR_DB_PATH.exists() and has_api_key() else "Sample corpus demo"
    corpus_label = "SQLite vector store" if VECTOR_DB_PATH.exists() else "JSONL sample corpus"
    llm_label = "Configured" if has_api_key() else "Not configured"
    return f"""<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>Patent Claim Charting Agent</title>
  <style>
    :root {{
      --ink: #1d2329;
      --muted: #5e6972;
      --line: #d6dde2;
      --paper: #ffffff;
      --band: #f3f5f6;
      --soft: #e8efed;
      --accent: #146c5f;
      --accent-dark: #0d4f45;
      --danger: #a83d2a;
      --warn-bg: #fff6e8;
    }}
    * {{ box-sizing: border-box; }}
    body {{
      margin: 0;
      font-family: Inter, ui-sans-serif, system-ui, -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif;
      color: var(--ink);
      background: var(--band);
    }}
    main {{
      padding: 28px 20px 44px;
    }}
    .input-wrap {{
      max-width: 1180px;
      margin: 0 auto;
    }}
    header {{
      display: grid;
      grid-template-columns: minmax(0, 1fr) 360px;
      gap: 22px;
      align-items: end;
      margin-bottom: 18px;
    }}
    h1 {{
      margin: 0 0 10px;
      font-size: clamp(28px, 4vw, 44px);
      line-height: 1.06;
      letter-spacing: 0;
    }}
    h2 {{
      margin: 0 0 12px;
      font-size: 15px;
      text-transform: uppercase;
      color: #34413f;
    }}
    p {{
      margin: 0;
      color: var(--muted);
      line-height: 1.55;
    }}
    .shell {{
      display: grid;
      grid-template-columns: 300px minmax(0, 1fr);
      gap: 16px;
      align-items: start;
    }}
    .panel, form {{
      border: 1px solid var(--line);
      background: var(--paper);
      border-radius: 8px;
      padding: 16px;
    }}
    .status-grid {{
      display: grid;
      grid-template-columns: repeat(2, minmax(0, 1fr));
      gap: 10px;
    }}
    .metric {{
      border: 1px solid var(--line);
      border-radius: 7px;
      padding: 10px;
      background: #fbfcfc;
      min-height: 72px;
    }}
    .metric strong, .step-index {{
      display: block;
      font-size: 20px;
      margin-bottom: 3px;
    }}
    .steps {{
      display: grid;
      gap: 10px;
      margin-top: 16px;
    }}
    .step {{
      display: grid;
      grid-template-columns: 34px 1fr;
      gap: 10px;
      align-items: start;
      padding: 10px;
      border: 1px solid var(--line);
      border-radius: 7px;
      background: #fbfcfc;
    }}
    .step-index {{
      width: 28px;
      height: 28px;
      border-radius: 999px;
      display: grid;
      place-items: center;
      background: var(--soft);
      color: #263331;
      font-size: 13px;
      font-weight: 800;
    }}
    .step strong {{
      display: block;
      font-size: 14px;
      margin-bottom: 2px;
    }}
    .step p, .metric p {{
      font-size: 13px;
    }}
    .step.is-active {{
      border-color: var(--accent);
      box-shadow: 0 0 0 2px rgba(20, 108, 95, 0.12);
    }}
    .step.is-active .step-index {{
      background: var(--accent);
      color: white;
    }}
    .step.is-done .step-index {{
      background: #dce8e5;
      color: var(--accent-dark);
    }}
    label {{
      display: block;
      font-weight: 800;
      margin-bottom: 7px;
    }}
    select, textarea, input[type="file"] {{
      width: 100%;
      border: 1px solid var(--line);
      border-radius: 6px;
      padding: 10px;
      font: inherit;
      color: var(--ink);
      background: white;
    }}
    .standard-checks {{
      display: grid;
      grid-template-columns: repeat(auto-fit, minmax(118px, 1fr));
      gap: 8px;
      border: 1px solid var(--line);
      border-radius: 6px;
      padding: 10px;
      background: white;
    }}
    .standard-check {{
      display: flex;
      align-items: center;
      gap: 8px;
      margin: 0;
      padding: 8px 9px;
      border: 1px solid var(--line);
      border-radius: 6px;
      background: #fbfcfc;
      font-weight: 800;
      cursor: pointer;
    }}
    .standard-check:has(input:checked) {{
      border-color: var(--accent);
      background: #eef7f4;
      color: var(--accent-dark);
    }}
    .standard-check input {{
      width: 16px;
      height: 16px;
      accent-color: var(--accent);
      flex: 0 0 auto;
    }}
    textarea {{
      min-height: 470px;
      resize: vertical;
      line-height: 1.45;
      font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
      font-size: 13px;
    }}
    input[type="file"] {{
      min-height: 44px;
    }}
    .upload-note {{
      margin: 7px 0 0;
      color: var(--muted);
      font-size: 12px;
      line-height: 1.4;
    }}
    .field {{
      margin-bottom: 16px;
    }}
    .controls {{
      display: flex;
      justify-content: space-between;
      gap: 12px;
      align-items: center;
      flex-wrap: wrap;
    }}
    button {{
      appearance: none;
      border: 0;
      border-radius: 6px;
      background: var(--accent);
      color: white;
      font-weight: 800;
      padding: 11px 15px;
      font-size: 15px;
      cursor: pointer;
    }}
    button:hover {{
      background: var(--accent-dark);
    }}
    button[aria-busy="true"] {{
      cursor: wait;
      background: var(--accent-dark);
    }}
    .orchestration {{
      display: none;
      border: 1px solid #b8d0ca;
      border-radius: 8px;
      padding: 16px;
      margin-bottom: 16px;
      background: #f7fbfa;
    }}
    .orchestration[aria-hidden="false"] {{
      display: block;
    }}
    .orchestration-head {{
      display: flex;
      justify-content: space-between;
      gap: 12px;
      align-items: baseline;
      margin-bottom: 14px;
    }}
    .orchestration-title {{
      color: var(--ink);
      font-weight: 800;
    }}
    .run-state {{
      border: 1px solid #bdd5cf;
      border-radius: 999px;
      padding: 4px 9px;
      background: white;
      color: var(--accent-dark);
      font-size: 13px;
      white-space: nowrap;
    }}
    .orchestration-grid {{
      display: grid;
      grid-template-columns: minmax(0, 1.2fr) minmax(260px, 0.8fr);
      gap: 14px;
    }}
    .flow-map {{
      display: grid;
      grid-template-columns: minmax(130px, 1fr) 32px minmax(130px, 1fr) 32px minmax(150px, 1.1fr);
      gap: 0;
      align-items: stretch;
    }}
    .flow-node {{
      position: relative;
      min-height: 118px;
      border: 1px solid var(--line);
      border-radius: 8px;
      padding: 11px;
      background: #fbfcfc;
      transition: border-color 180ms ease, box-shadow 180ms ease, transform 180ms ease;
    }}
    .flow-node.is-active {{
      border-color: var(--accent);
      box-shadow: 0 0 0 2px rgba(20, 108, 95, 0.14);
      transform: translateY(-1px);
    }}
    .flow-node.is-active::before {{
      content: "";
      position: absolute;
      inset: -1px;
      border-radius: inherit;
      border: 1px solid rgba(20, 108, 95, 0.55);
      animation: node-pulse 1s ease-in-out infinite alternate;
      pointer-events: none;
    }}
    .flow-node.is-done {{
      border-color: #bdd5cf;
      background: #f6faf9;
    }}
    .flow-edge {{
      position: relative;
      min-height: 118px;
    }}
    .flow-edge::before {{
      content: "";
      position: absolute;
      top: 50%;
      left: 5px;
      right: 5px;
      height: 2px;
      background: #bfccc9;
    }}
    .flow-edge::after {{
      content: "";
      position: absolute;
      top: calc(50% - 4px);
      right: 3px;
      width: 0;
      height: 0;
      border-top: 5px solid transparent;
      border-bottom: 5px solid transparent;
      border-left: 7px solid #bfccc9;
    }}
    .flow-edge.is-active::before,
    .flow-edge.is-done::before {{
      background: var(--accent);
    }}
    .flow-edge.is-active::after,
    .flow-edge.is-done::after {{
      border-left-color: var(--accent);
    }}
    .flow-edge.is-active .packet {{
      display: block;
    }}
    .packet {{
      display: none;
      position: absolute;
      top: calc(50% - 4px);
      left: 4px;
      width: 8px;
      height: 8px;
      border-radius: 999px;
      background: var(--accent);
      animation: packet-flow 1.15s linear infinite;
    }}
    .fanout-row {{
      display: grid;
      grid-template-columns: minmax(130px, 1fr) 32px minmax(130px, 1fr) 32px minmax(150px, 1.1fr);
      gap: 0;
      align-items: stretch;
      margin-top: 12px;
    }}
    .subagent-board {{
      border: 1px solid var(--line);
      border-radius: 8px;
      background: white;
      padding: 12px;
      margin-top: 12px;
    }}
    .handoff {{
      display: flex;
      justify-content: flex-end;
      padding-right: calc((100% - 64px) / 5);
    }}
    .handoff span {{
      display: block;
      width: 2px;
      height: 14px;
      background: #bfccc9;
    }}
    .handoff.is-active span,
    .handoff.is-done span {{
      background: var(--accent);
    }}
    .subagent-head {{
      display: flex;
      justify-content: space-between;
      gap: 10px;
      align-items: center;
      margin-bottom: 10px;
    }}
    .subagent-head strong {{
      font-size: 14px;
    }}
    .progress-text {{
      color: var(--muted);
      font-size: 13px;
      white-space: nowrap;
    }}
    .subagent-grid {{
      display: grid;
      grid-template-columns: repeat(auto-fit, minmax(190px, 1fr));
      gap: 10px;
    }}
    .subagent-card {{
      border: 1px solid var(--line);
      border-radius: 7px;
      padding: 10px;
      background: #fbfcfc;
    }}
    .subagent-card.is-running {{
      border-color: var(--accent);
      box-shadow: 0 0 0 2px rgba(20, 108, 95, 0.12);
    }}
    .subagent-card.is-completed {{
      border-color: #bdd5cf;
      background: #f6faf9;
    }}
    .subagent-card.is-failed {{
      border-color: var(--danger);
      background: #fff8f5;
    }}
    .subagent-top {{
      display: flex;
      justify-content: space-between;
      gap: 10px;
      align-items: flex-start;
      margin-bottom: 8px;
    }}
    .subagent-id {{
      display: block;
      color: var(--ink);
      font-size: 13px;
      font-weight: 800;
    }}
    .element-label {{
      color: var(--muted);
      font-size: 12px;
    }}
    .state-badge {{
      border-radius: 999px;
      padding: 3px 7px;
      background: var(--soft);
      color: #34413f;
      font-size: 11px;
      font-weight: 800;
      text-transform: uppercase;
    }}
    .subagent-card.is-running .state-badge {{
      background: var(--accent);
      color: white;
    }}
    .subagent-card.is-completed .state-badge {{
      background: #dce8e5;
      color: var(--accent-dark);
    }}
    .subagent-card.is-failed .state-badge {{
      background: var(--danger);
      color: white;
    }}
    .mini-flow {{
      display: grid;
      grid-template-columns: 1fr 18px 1fr 18px 1fr;
      gap: 0;
      align-items: center;
      color: var(--muted);
      font-size: 11px;
    }}
    .mini-step {{
      border: 1px solid var(--line);
      border-radius: 999px;
      padding: 4px 6px;
      text-align: center;
      background: white;
    }}
    .mini-edge {{
      height: 1px;
      background: #bfccc9;
    }}
    .subagent-card.is-running .mini-step,
    .subagent-card.is-running .mini-edge {{
      border-color: #bdd5cf;
      background: #f1f8f6;
      color: var(--accent-dark);
    }}
    .subagent-card.is-completed .mini-step,
    .subagent-card.is-completed .mini-edge {{
      border-color: #bdd5cf;
      background: #edf6f3;
      color: var(--accent-dark);
    }}
    .event-feed {{
      border: 1px solid var(--line);
      border-radius: 8px;
      background: white;
      padding: 12px;
      min-height: 100%;
    }}
    .event-feed h3 {{
      margin: 0 0 10px;
      font-size: 14px;
    }}
    .event-list {{
      display: grid;
      gap: 8px;
      margin: 0;
      padding: 0;
      list-style: none;
      max-height: 360px;
      overflow: auto;
    }}
    .event-list li {{
      display: grid;
      grid-template-columns: 10px 1fr;
      gap: 8px;
      align-items: start;
      color: var(--muted);
      font-size: 12px;
      line-height: 1.4;
    }}
    .event-list li::before {{
      content: "";
      width: 7px;
      height: 7px;
      margin-top: 5px;
      border-radius: 999px;
      background: #b9c8c5;
    }}
    .event-list li.is-running::before {{
      background: var(--accent);
      animation: dot-pulse 0.9s ease-in-out infinite alternate;
    }}
    .event-list li.is-completed::before {{
      background: var(--accent-dark);
    }}
    .event-list li.is-failed::before {{
      background: var(--danger);
    }}
    .tree-ui {{
      display: none;
      border: 1px solid var(--line);
      border-radius: 8px;
      margin: 20px auto 0;
      background: var(--paper);
      overflow: hidden;
      width: min(100%, 1800px);
    }}
    .tree-ui[aria-hidden="false"] {{
      display: block;
    }}
    .tree-topbar {{
      display: flex;
      gap: 14px;
      align-items: center;
      min-height: 54px;
      padding: 0 16px;
      border-bottom: 1px solid var(--line);
      background: #fbfcfc;
    }}
    .tree-brand, .tree-doc {{
      display: flex;
      gap: 8px;
      align-items: center;
      min-width: 0;
    }}
    .tree-brand {{
      font-weight: 800;
      color: var(--ink);
    }}
    .tree-mark {{
      width: 24px;
      height: 24px;
      border-radius: 6px;
      display: grid;
      place-items: center;
      background: var(--accent);
      color: white;
      font-weight: 900;
    }}
    .tree-doc {{
      color: var(--muted);
      font-size: 13px;
    }}
    .tree-doc strong {{
      max-width: 320px;
      overflow: hidden;
      text-overflow: ellipsis;
      white-space: nowrap;
      color: var(--ink);
    }}
    .tree-spacer {{
      flex: 1;
    }}
    .tree-count, .tree-runstate, .tree-side-count {{
      border-radius: 999px;
      padding: 3px 8px;
      background: var(--soft);
      color: var(--muted);
      font-size: 12px;
      font-weight: 800;
      white-space: nowrap;
    }}
    .tree-runstate {{
      display: inline-flex;
      align-items: center;
      gap: 7px;
      color: var(--accent-dark);
      background: #eef7f4;
    }}
    .tree-runstate.is-done {{
      color: #17633b;
      background: #e8f7ee;
    }}
    .result-link {{
      display: none;
      border-radius: 6px;
      padding: 8px 10px;
      background: var(--accent);
      color: white;
      font-size: 13px;
      font-weight: 900;
      text-decoration: none;
      white-space: nowrap;
    }}
    .result-link.is-visible {{
      display: inline-flex;
    }}
    .result-link:hover {{
      background: var(--accent-dark);
    }}
    .pipeline-rail {{
      display: grid;
      grid-template-columns: repeat(5, minmax(0, 1fr));
      gap: 8px;
      padding: 10px 14px;
      border-bottom: 1px solid var(--line);
      background: white;
    }}
    .pipeline-step {{
      display: flex;
      align-items: center;
      gap: 7px;
      min-width: 0;
      color: var(--muted);
      font-size: 12px;
      font-weight: 800;
    }}
    .pipeline-step.is-running {{
      color: var(--accent-dark);
    }}
    .pipeline-step.is-completed {{
      color: #17633b;
    }}
    .status-dot {{
      width: 8px;
      height: 8px;
      border-radius: 999px;
      flex: 0 0 auto;
      background: #b9c8c5;
    }}
    .status-dot.is-running {{
      background: var(--accent);
      animation: dot-pulse 0.9s ease-in-out infinite alternate;
    }}
    .status-dot.is-completed {{
      background: #17633b;
    }}
    .status-dot.is-failed {{
      background: var(--danger);
    }}
    .thinking-dots {{
      display: inline-flex;
      gap: 3px;
      align-items: center;
    }}
    .thinking-dots span {{
      width: 4px;
      height: 4px;
      border-radius: 999px;
      background: var(--accent);
      animation: think-bounce 1s infinite ease-in-out;
    }}
    .thinking-dots span:nth-child(2) {{ animation-delay: 0.15s; }}
    .thinking-dots span:nth-child(3) {{ animation-delay: 0.3s; }}
    .tree-body {{
      display: grid;
      grid-template-columns: minmax(0, 1fr) 390px;
      min-height: calc(100vh - 210px);
    }}
    .tree-canvas {{
      overflow-x: auto;
      overflow-y: visible;
      padding: 26px 22px;
      background-image: radial-gradient(circle at 1px 1px, rgba(0,0,0,0.05) 1px, transparent 0);
      background-size: 24px 24px;
      background-color: #f8faf9;
    }}
    .tree-wrap {{
      min-width: 1040px;
    }}
    .tree-root {{
      display: flex;
      justify-content: center;
    }}
    .tree-root-card {{
      min-width: 360px;
      text-align: center;
      border: 1px solid var(--line);
      border-radius: 8px;
      padding: 14px 20px;
      background: white;
      box-shadow: 0 1px 2px rgba(29, 35, 41, 0.05);
    }}
    .tree-root-kicker, .node-kicker {{
      color: var(--accent-dark);
      font-size: 10px;
      font-weight: 900;
      letter-spacing: 0.08em;
      text-transform: uppercase;
    }}
    .tree-root-title {{
      margin-top: 4px;
      color: var(--ink);
      font-size: 15px;
      font-weight: 900;
    }}
    .tree-root-meta {{
      margin-top: 3px;
      color: var(--muted);
      font-size: 12px;
    }}
    .tree-edges {{
      display: block;
      width: 100%;
      height: 62px;
    }}
    .tree-edges path {{
      stroke: #b9c8c5;
      stroke-width: 1.5;
    }}
    .tree-edges path.is-running {{
      stroke: var(--accent);
      stroke-dasharray: 4 4;
      animation: edge-flow 1.2s linear infinite;
    }}
    .tree-edges path.is-completed {{
      stroke: #17633b;
    }}
    .tree-agent-row {{
      display: grid;
      gap: 12px;
    }}
    .tree-agent-col {{
      min-width: 0;
    }}
    .tree-agent-card {{
      border: 1px solid var(--line);
      border-radius: 8px;
      padding: 12px;
      background: white;
      box-shadow: 0 1px 2px rgba(29, 35, 41, 0.05);
    }}
    .tree-agent-card.is-running {{
      border-color: var(--accent);
      box-shadow: 0 0 0 3px rgba(20, 108, 95, 0.1);
    }}
    .tree-agent-card.is-completed {{
      border-color: #bdd5cf;
      background: #fbfffd;
    }}
    .tree-agent-card.is-failed {{
      border-color: var(--danger);
      background: #fff8f5;
    }}
    .tree-agent-head {{
      display: flex;
      gap: 6px;
      align-items: center;
      margin-bottom: 7px;
      color: var(--muted);
      font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
      font-size: 11px;
    }}
    .tree-agent-id {{
      color: var(--ink);
      font-weight: 900;
    }}
    .tree-agent-label {{
      margin-left: auto;
      border-radius: 5px;
      padding: 1px 6px;
      background: var(--soft);
      color: var(--muted);
      font-size: 10px;
    }}
    .tree-agent-text {{
      min-height: 34px;
      margin-bottom: 10px;
      color: var(--ink);
      font-size: 12px;
      line-height: 1.35;
      display: -webkit-box;
      -webkit-line-clamp: 2;
      -webkit-box-orient: vertical;
      overflow: hidden;
    }}
    .tree-tools {{
      display: grid;
      gap: 4px;
      margin-bottom: 8px;
      border-radius: 7px;
      padding: 7px;
      background: #f4f7f6;
    }}
    .tree-tool {{
      display: flex;
      align-items: center;
      gap: 6px;
      color: var(--muted);
      font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
      font-size: 11px;
    }}
    .tree-tool.is-running {{
      color: var(--accent-dark);
    }}
    .tree-tool-detail {{
      margin-left: auto;
      color: var(--muted);
      font-family: var(--font-sans);
      font-size: 10px;
    }}
    .tree-thought {{
      min-height: 32px;
      margin-bottom: 8px;
      color: var(--ink);
      font-size: 11px;
      font-style: italic;
      line-height: 1.4;
    }}
    .tree-muted {{
      color: var(--muted);
    }}
    .stream-caret {{
      display: inline-block;
      width: 1px;
      height: 1em;
      margin-left: 2px;
      vertical-align: text-bottom;
      background: var(--accent);
      animation: caret-blink 1s steps(2) infinite;
    }}
    .tree-result {{
      border-top: 1px dashed var(--line);
      padding-top: 8px;
    }}
    .tree-context {{
      border-top: 1px dashed var(--line);
      padding-top: 8px;
      display: grid;
      gap: 7px;
    }}
    .tree-context-label {{
      color: var(--muted);
      font-size: 10px;
      font-weight: 900;
      text-transform: uppercase;
    }}
    .tree-context-item {{
      display: grid;
      gap: 3px;
      padding: 8px;
      background: #f7faf9;
      border: 1px solid #dce7e3;
      border-radius: 6px;
      color: #4b5a57;
      font-size: 11px;
      line-height: 1.35;
    }}
    .tree-context-item strong {{
      color: #263431;
    }}
    .tree-result-row {{
      display: flex;
      gap: 7px;
      align-items: center;
      margin-bottom: 3px;
    }}
    .tree-result-cite, .tree-hit-cite, .tree-chart-citetext {{
      font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
      font-size: 10px;
    }}
    .tree-result-title, .tree-hit-title {{
      color: var(--muted);
      font-size: 10px;
      line-height: 1.3;
    }}
    .conf {{
      display: inline-flex;
      align-items: center;
      border-radius: 999px;
      padding: 2px 7px;
      font-size: 10px;
      font-weight: 900;
      text-transform: uppercase;
    }}
    .conf.is-high {{ background: #dcfce7; color: #166534; }}
    .conf.is-medium {{ background: #fef3c7; color: #92400e; }}
    .conf.is-low {{ background: #fee2e2; color: #991b1b; }}
    .tree-sub-edges {{
      height: 16px;
      position: relative;
    }}
    .tree-sub-edges::before {{
      content: "";
      position: absolute;
      top: 0;
      bottom: 0;
      left: 50%;
      width: 1px;
      background: #b9c8c5;
    }}
    .tree-hits {{
      display: grid;
      gap: 4px;
    }}
    .tree-hit {{
      display: flex;
      gap: 7px;
      align-items: flex-start;
      border: 1px solid var(--line);
      border-radius: 6px;
      padding: 6px 7px;
      background: white;
    }}
    .tree-hit.is-selected {{
      border-color: var(--accent);
      background: #eef7f4;
      box-shadow: 0 0 0 2px rgba(20, 108, 95, 0.08);
    }}
    .tree-hit-rank {{
      width: 17px;
      height: 17px;
      border-radius: 5px;
      display: grid;
      place-items: center;
      background: var(--soft);
      color: var(--muted);
      font-size: 10px;
      font-weight: 900;
      flex: 0 0 auto;
    }}
    .tree-hit.is-selected .tree-hit-rank {{
      background: var(--accent);
      color: white;
    }}
    .tree-hit-body {{
      min-width: 0;
      flex: 1;
    }}
    .tree-hit-score {{
      color: var(--muted);
      font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
      font-size: 10px;
    }}
    .tree-sidebar {{
      display: flex;
      flex-direction: column;
      min-height: 0;
      border-left: 1px solid var(--line);
      background: white;
    }}
    .tree-side-section {{
      display: flex;
      flex-direction: column;
      min-height: 0;
      flex: 1;
    }}
    .tree-side-section:first-child {{
      border-bottom: 1px solid var(--line);
    }}
    .tree-side-head {{
      display: flex;
      justify-content: space-between;
      align-items: center;
      padding: 12px 14px;
      border-bottom: 1px solid var(--line);
      color: var(--ink);
      font-size: 12px;
      font-weight: 900;
    }}
    .tree-side-events, .tree-side-chart {{
      overflow: auto;
      padding: 9px 10px;
      display: grid;
      gap: 5px;
    }}
    .tree-side-empty {{
      color: var(--muted);
      font-size: 12px;
      padding: 8px;
    }}
    .tree-side-event {{
      display: flex;
      gap: 6px;
      align-items: baseline;
      border-radius: 5px;
      padding: 5px 6px;
      font-size: 11px;
    }}
    .tree-side-event-kind {{
      border-radius: 4px;
      padding: 1px 5px;
      background: var(--soft);
      color: var(--muted);
      font-size: 9px;
      font-weight: 900;
      text-transform: uppercase;
      flex: 0 0 auto;
    }}
    .tree-side-event-kind.is-thought {{ background: #eef7f4; color: var(--accent-dark); }}
    .tree-side-event-kind.is-context {{ background: #fef3c7; color: #92400e; }}
    .tree-side-event-kind.is-retrieve {{ background: #e0f2fe; color: #155e75; }}
    .tree-side-event-kind.is-result {{ background: #dcfce7; color: #166534; }}
    .tree-side-event-kind.is-spawn {{ background: #e8eef0; color: #34413f; }}
    .tree-side-event-label {{
      color: var(--ink);
      line-height: 1.35;
    }}
    .tree-chart-row {{
      display: grid;
      grid-template-columns: 34px 1fr auto;
      gap: 8px;
      align-items: start;
      border: 1px solid var(--line);
      border-radius: 6px;
      padding: 8px;
      background: white;
      font-size: 11px;
    }}
    .tree-chart-row.has-result {{
      border-color: #bdd5cf;
      background: #fbfffd;
    }}
    .tree-chart-label {{
      color: var(--accent-dark);
      font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
      font-size: 10px;
      font-weight: 900;
    }}
    .tree-chart-text {{
      color: var(--ink);
      line-height: 1.35;
    }}
    .tree-chart-cite {{
      display: flex;
      flex-direction: column;
      align-items: flex-end;
      gap: 3px;
      text-align: right;
    }}
    .node-kicker {{
      display: block;
      color: var(--muted);
      font-size: 11px;
      font-weight: 800;
      letter-spacing: 0.03em;
      text-transform: uppercase;
    }}
    .node-title {{
      display: block;
      margin-top: 5px;
      color: var(--ink);
      font-size: 14px;
      font-weight: 800;
    }}
    .node-detail {{
      margin-top: 6px;
      font-size: 12px;
      line-height: 1.4;
    }}
    .node-signal {{
      position: absolute;
      right: 9px;
      bottom: 9px;
      width: 9px;
      height: 9px;
      border-radius: 999px;
      background: #b9c8c5;
    }}
    .flow-node.is-active .node-signal {{
      background: var(--accent);
      animation: dot-pulse 0.9s ease-in-out infinite alternate;
    }}
    .flow-node.is-done .node-signal {{
      background: var(--accent-dark);
    }}
    body.is-working textarea,
    body.is-working input,
    body.is-working select {{
      opacity: 0.72;
    }}
    .error {{
      color: var(--danger);
      font-weight: 800;
      margin: 0 0 14px;
    }}
    .notice {{
      border: 1px solid var(--line);
      border-radius: 8px;
      padding: 12px 14px;
      margin: 0 0 14px;
      background: var(--warn-bg);
    }}
    .hint {{
      font-size: 13px;
    }}
    @keyframes dot-pulse {{
      from {{ opacity: 0.45; transform: scale(0.9); }}
      to {{ opacity: 1; transform: scale(1.15); }}
    }}
    @keyframes think-bounce {{
      0%, 80%, 100% {{ transform: translateY(0); opacity: 0.4; }}
      40% {{ transform: translateY(-3px); opacity: 1; }}
    }}
    @keyframes caret-blink {{
      0%, 50% {{ opacity: 1; }}
      51%, 100% {{ opacity: 0; }}
    }}
    @keyframes edge-flow {{
      from {{ stroke-dashoffset: 8; }}
      to {{ stroke-dashoffset: 0; }}
    }}
    @keyframes node-pulse {{
      from {{ opacity: 0.35; }}
      to {{ opacity: 1; }}
    }}
    @keyframes packet-flow {{
      from {{ transform: translateX(0); opacity: 0.35; }}
      20% {{ opacity: 1; }}
      to {{ transform: translateX(24px); opacity: 0.35; }}
    }}
    @media (max-width: 860px) {{
      header, .shell {{
        grid-template-columns: 1fr;
      }}
      .status-grid {{
        grid-template-columns: 1fr;
      }}
      .orchestration-grid,
      .flow-map,
      .fanout-row {{
        grid-template-columns: 1fr;
      }}
      .handoff {{
        display: none;
      }}
      .flow-node {{
        min-height: auto;
      }}
      .flow-edge {{
        min-height: 24px;
      }}
      .flow-edge::before {{
        top: 4px;
        bottom: 4px;
        left: 24px;
        width: 2px;
        height: auto;
      }}
      .flow-edge::after {{
        top: auto;
        right: auto;
        left: 20px;
        bottom: 3px;
        border-left: 5px solid transparent;
        border-right: 5px solid transparent;
        border-top: 7px solid #bfccc9;
        border-bottom: 0;
      }}
      .flow-edge.is-active::after,
      .flow-edge.is-done::after {{
        border-top-color: var(--accent);
        border-left-color: transparent;
      }}
      .tree-topbar {{
        flex-wrap: wrap;
        height: auto;
        padding: 12px;
      }}
      .pipeline-rail,
      .tree-body {{
        grid-template-columns: 1fr;
      }}
      .tree-wrap {{
        min-width: 760px;
      }}
      .tree-sidebar {{
        border-left: 0;
        border-top: 1px solid var(--line);
      }}
    }}
  </style>
</head>
<body>
  <main>
    <div class="input-wrap">
      <header>
      <div>
        <h1>Patent Claim Charting Agent</h1>
        <p>Paste claim text, choose a 3GPP standard filter, and generate a cited chart with rationale and retrieval visibility.</p>
      </div>
      <div class="panel">
        <div class="status-grid">
          <div class="metric"><strong>{html.escape(mode)}</strong><p>Active pipeline</p></div>
          <div class="metric"><strong>{html.escape(llm_label)}</strong><p>OPENAI_API_KEY</p></div>
          <div class="metric"><strong>{html.escape(corpus_label)}</strong><p>Retrieval source</p></div>
          <div class="metric"><strong>DOCX</strong><p>Export format</p></div>
        </div>
      </div>
      </header>
      {error_html}
      <div class="shell">
      <aside class="panel">
        <h2>Pipeline Status</h2>
        <div class="steps" id="pipeline-steps">
          <div class="step" data-step="0"><span class="step-index">1</span><div><strong>Parse claim text</strong><p>Extract title, abstract, claims, and element labels.</p></div></div>
          <div class="step" data-step="1"><span class="step-index">2</span><div><strong>Filter standards</strong><p>Scope retrieval to the selected LTE standard or all indexed standards.</p></div></div>
          <div class="step" data-step="2"><span class="step-index">3</span><div><strong>Find patent context</strong><p>Select claim-relevant patent passages before standard retrieval.</p></div></div>
          <div class="step" data-step="3"><span class="step-index">4</span><div><strong>Retrieve evidence</strong><p>Rank matching standard passages for each claim element.</p></div></div>
          <div class="step" data-step="4"><span class="step-index">5</span><div><strong>Explain chart</strong><p>Show selected evidence, rationale, confidence, and alternative hits.</p></div></div>
        </div>
      </aside>
      <form method="post" action="/generate" id="chart-form" enctype="multipart/form-data">
        <div class="field">
          <label id="standard-label">Standard Filters</label>
          <div class="standard-checks" id="standard-checks" role="group" aria-labelledby="standard-label">
{standard_controls}
          </div>
          <p class="upload-note">Select any combination of standards. Use All standards alone to search the full local database.</p>
        </div>
        <div class="field">
          <label for="patent_pdf">Full Patent PDF Context</label>
          <input id="patent_pdf" name="patent_pdf" type="file" accept="application/pdf,.pdf">
          <p class="upload-note">Optional. The uploaded patent is used only to select context snippets for the element sub-agents; it is not used to create chart rows.</p>
        </div>
        <div class="field">
          <label for="patent_text">Claim Text To Chart</label>
          <textarea id="patent_text" name="patent_text">{html.escape(sample)}</textarea>
        </div>
        <div class="controls">
          <p class="hint">Paste only the claims or claim elements to chart. Blank claim text uses the bundled sample.</p>
          <button type="submit" id="generate-button">Generate Chart</button>
        </div>
      </form>
      </div>
    </div>
    <section class="tree-ui" id="tree-ui" aria-hidden="true" aria-live="polite">
      <div class="tree-topbar">
        <div class="tree-brand"><span class="tree-mark">P</span><span>Patent Charting Agent</span></div>
        <div class="tree-doc"><strong id="tree-doc-title">Claim chart run</strong><span id="tree-doc-standard">All standards</span></div>
        <div class="tree-spacer"></div>
        <span class="tree-count" id="tree-count">0/0 elements</span>
        <span class="tree-runstate" id="tree-runstate"><span class="thinking-dots"><span></span><span></span><span></span></span> Running</span>
        <a class="result-link" id="view-result-link" href="#">View final result</a>
      </div>
      <div class="pipeline-rail" id="tree-rail"></div>
      <div class="tree-body">
        <div class="tree-canvas">
          <div class="tree-wrap">
            <div class="tree-root">
              <div class="tree-root-card">
                <div class="tree-root-kicker">COORDINATOR · CLAIM DECOMPOSER</div>
                <div class="tree-root-title" id="tree-root-title">Waiting for claim elements</div>
                <div class="tree-root-meta" id="tree-root-meta">fan-out starts after parsing</div>
              </div>
            </div>
            <svg class="tree-edges" id="tree-edges" viewBox="0 0 100 60" preserveAspectRatio="none" aria-hidden="true"></svg>
            <div class="tree-agent-row" id="tree-agent-row"></div>
          </div>
        </div>
        <aside class="tree-sidebar">
          <section class="tree-side-section">
            <div class="tree-side-head"><span>Event stream</span><span class="tree-side-count" id="tree-event-count">0</span></div>
            <div class="tree-side-events" id="tree-events"><div class="tree-side-empty">Waiting for events...</div></div>
          </section>
          <section class="tree-side-section">
            <div class="tree-side-head"><span>Claim chart</span><span class="tree-side-count" id="tree-chart-count">0/0</span></div>
            <div class="tree-side-chart" id="tree-chart"><div class="tree-side-empty">Rows fill in as sub-agents return results.</div></div>
          </section>
        </aside>
      </div>
    </section>
  </main>
  <script>
{HOME_SCRIPT}
  </script>
</body>
</html>
"""


def _normalize_standards(values: list[str]) -> str:
    valid = {option_value for option_value, _ in STANDARD_OPTIONS}
    selected: list[str] = []
    for raw_value in values:
        for part in raw_value.split(","):
            value = part.strip()
            if not value or value not in valid or value in selected:
                continue
            selected.append(value)
    return ", ".join(selected)


def _selected_standard_values(standard: str) -> tuple[str, ...]:
    if not standard:
        return ()
    valid = {option_value for option_value, _ in STANDARD_OPTIONS}
    values = []
    for part in standard.split(","):
        value = part.strip()
        if value and value in valid and value not in values:
            values.append(value)
    return tuple(values)


def render_alternatives(chart) -> str:
    rows = []
    for analysis in chart.analyses:
        for rank, hit in enumerate(analysis.alternatives, start=1):
            evidence = evidence_block_for_hit(hit)
            rows.append(
                "<tr>"
                f"<td><strong>{html.escape(analysis.element.element_label)}</strong><br>{html.escape(analysis.element.text)}</td>"
                f"<td>{rank}</td>"
                f"<td><strong>{html.escape(evidence.citation)}</strong></td>"
                f"<td>{html.escape(evidence.excerpt)}</td>"
                "</tr>"
            )
    if not rows:
        return ""
    return f"""    <section class="alternatives">
      <h2>Retrieval Alternatives</h2>
      <p>Additional retrieved passages considered for each claim element. These are not the selected evidence, but they explain the retrieval neighborhood behind the chart.</p>
      <table>
        <thead>
          <tr>
            <th>Claim Element</th>
            <th>Rank</th>
            <th>Alternative Passage</th>
            <th>Text</th>
          </tr>
        </thead>
        <tbody>
          {''.join(rows)}
        </tbody>
      </table>
    </section>"""


RESULT_CSS = """
    .alternatives {
      margin-top: 30px;
    }
    .alternatives p {
      margin-top: 0;
      max-width: 820px;
    }
    .alternatives th:nth-child(2),
    .alternatives td:nth-child(2) {
      width: 72px;
      text-align: right;
      white-space: nowrap;
    }
    .actions a:hover {
      background: #0d4f45;
    }
"""


HOME_SCRIPT = """(function () {
    var form = document.getElementById("chart-form");
    if (!form || !window.fetch || !window.URLSearchParams) {
      return;
    }

    var tree = document.getElementById("tree-ui");
    var button = document.getElementById("generate-button");
    var resultLink = document.getElementById("view-result-link");
    var standardChecks = document.getElementById("standard-checks");
    var events = [];
    var cursor = 0;
    var resultUrl = "";
    var stageLabels = [
      { id: "parse", label: "Parse" },
      { id: "scope", label: "Scope" },
      { id: "context", label: "Patent context" },
      { id: "fanout", label: "Fan out" },
      { id: "merge", label: "Merge" },
      { id: "export", label: "DOCX" }
    ];

    function initialState() {
      return {
        stages: stageLabels.map(function (stage) {
          return { id: stage.id, label: stage.label, status: "idle", detail: "" };
        }),
        elements: [],
        agents: {},
        completedIds: {},
        completedCount: 0,
        totalCount: 0,
        eventCount: 0,
        lastEvent: null,
        exportDone: false
      };
    }

    function reduceState(sourceEvents) {
      var state = initialState();
      sourceEvents.forEach(function (event) {
        applyEvent(state, event);
      });
      state.totalCount = state.elements.length;
      state.completedCount = Object.keys(state.completedIds).length;
      return state;
    }

    function applyEvent(state, event) {
      state.eventCount += 1;
      state.lastEvent = event;
      if (event.type === "pipeline.stage") {
        var stage = state.stages.find(function (item) { return item.id === event.stage; });
        if (stage) {
          stage.status = event.status || "idle";
          stage.detail = event.detail || "";
        }
        if (event.stage === "export" && event.status === "completed") {
          state.exportDone = true;
        }
      } else if (event.type === "element.discovered") {
        if (!state.elements.some(function (item) { return item.label === event.element_label; })) {
          state.elements.push({ label: event.element_label, text: event.text || "", discovered: true });
        }
      } else if (event.type === "patent_context.selected") {
        var contextElement = ensureElement(state, event.element_label);
        contextElement.patentContext = event.snippets || [];
      } else if (event.type === "subagent.state") {
        var agent = ensureAgent(state, event.agent_id, event.element_label);
        agent.state = event.state || agent.state;
        agent.element_label = event.element_label || agent.element_label;
        if (event.state === "completed") {
          state.completedIds[event.agent_id] = true;
        }
      } else if (event.type === "subagent.tool") {
        var toolAgent = ensureAgent(state, event.agent_id, "");
        toolAgent.tools[event.tool] = event.status || "idle";
        toolAgent.tools[event.tool + "_detail"] = event.detail || "";
      } else if (event.type === "subagent.thought") {
        ensureAgent(state, event.agent_id, "").thoughts.push({ text: event.text || "", at: event.at || 0 });
      } else if (event.type === "subagent.patent_context") {
        ensureAgent(state, event.agent_id, "").patentContext = event.snippets || [];
      } else if (event.type === "subagent.retrieval") {
        ensureAgent(state, event.agent_id, "").hits = event.hits || [];
      } else if (event.type === "subagent.result") {
        var resultAgent = ensureAgent(state, event.agent_id, "");
        resultAgent.confidence = event.confidence || "low";
        resultAgent.selected = event.selected || null;
        resultAgent.rationale = event.rationale || "";
      }
    }

    function ensureAgent(state, agentId, elementLabel) {
      var id = agentId || "agent";
      if (!state.agents[id]) {
        state.agents[id] = {
          id: id,
          element_label: elementLabel || "",
          state: "queued",
          tools: { retrieve: "idle", analyze: "idle" },
          thoughts: [],
          patentContext: [],
          hits: [],
          confidence: null,
          selected: null,
          rationale: ""
        };
      }
      if (elementLabel) {
        state.agents[id].element_label = elementLabel;
      }
      return state.agents[id];
    }

    function ensureElement(state, label) {
      var existing = state.elements.find(function (item) { return item.label === label; });
      if (existing) {
        return existing;
      }
      var created = { label: label || "", text: "", discovered: false, patentContext: [] };
      state.elements.push(created);
      return created;
    }

    function render() {
      var state = reduceState(events);
      var agents = orderedAgents(state);
      renderTop(state);
      renderRail(state);
      renderRoot(state);
      renderEdges(agents);
      renderAgents(state, agents);
      renderEventStream(state, agents);
      renderChart(state, agents);
    }

    function orderedAgents(state) {
      return Object.keys(state.agents).sort(function (left, right) {
        return agentSortKey(left) - agentSortKey(right);
      }).map(function (id) {
        return state.agents[id];
      });
    }

    function renderTop(state) {
      var selectedValues = selectedStandardValues();
      document.getElementById("tree-doc-standard").textContent = selectedValues.length ? selectedValues.join(", ") : "All standards";
      document.getElementById("tree-count").textContent = state.completedCount + "/" + state.totalCount + " elements";
      var runstate = document.getElementById("tree-runstate");
      if (state.exportDone) {
        runstate.classList.add("is-done");
        runstate.textContent = "Chart ready";
      } else {
        runstate.classList.remove("is-done");
        runstate.innerHTML = '<span class="thinking-dots"><span></span><span></span><span></span></span> Running';
      }
    }

    function standardInputs() {
      return Array.from(document.querySelectorAll('input[name="standard"]'));
    }

    function selectedStandardValues() {
      return standardInputs().filter(function (input) {
        return input.checked;
      }).map(function (input) {
        return input.value;
      }).filter(Boolean);
    }

    function syncStandardChecks(changed) {
      var inputs = standardInputs();
      var allInput = inputs.find(function (input) { return !input.value; });
      if (!allInput) {
        return;
      }
      if (changed === allInput && allInput.checked) {
        inputs.forEach(function (input) {
          if (input !== allInput) {
            input.checked = false;
          }
        });
      } else if (changed && changed !== allInput && changed.checked) {
        allInput.checked = false;
      }
      if (!inputs.some(function (input) { return input.checked; })) {
        allInput.checked = true;
      }
    }

    function renderRail(state) {
      document.getElementById("tree-rail").innerHTML = state.stages.map(function (stage) {
        return '<div class="pipeline-step is-' + escapeHtml(stage.status) + '">' +
          '<span class="status-dot is-' + escapeHtml(stage.status) + '"></span>' +
          '<span>' + escapeHtml(stage.label) + '</span></div>';
      }).join("");
    }

    function renderRoot(state) {
      var parsed = state.elements.filter(function (item) { return item.discovered; }).length;
      document.getElementById("tree-root-title").textContent =
        state.totalCount ? "Independent claim · " + state.totalCount + " elements" : "Waiting for claim elements";
      document.getElementById("tree-root-meta").textContent =
        parsed + "/" + state.totalCount + " parsed · fan-out to parallel sub-agents";
    }

    function renderEdges(agents) {
      var count = Math.max(agents.length, 1);
      var width = count * 100;
      var rootX = count * 50;
      var paths = agents.map(function (agent, index) {
        var x = (index + 0.5) * 100;
        var state = agent ? agent.state : "queued";
        return '<path class="is-' + escapeHtml(state) + '" d="M ' + rootX + ' 0 C ' + rootX + ' 40, ' + x + ' 20, ' + x + ' 60" fill="none"></path>';
      }).join("");
      var svg = document.getElementById("tree-edges");
      svg.setAttribute("viewBox", "0 0 " + width + " 60");
      svg.innerHTML = paths;
    }

    function renderAgents(state, agents) {
      var row = document.getElementById("tree-agent-row");
      row.style.gridTemplateColumns = "repeat(" + Math.max(agents.length, 1) + ", minmax(0, 1fr))";
      if (!agents.length) {
        row.innerHTML = '<div class="tree-agent-col"><div class="tree-agent-card"><div class="tree-agent-head"><span class="status-dot is-idle"></span><span class="tree-agent-id">waiting</span></div><div class="tree-agent-text">Sub-agents appear here after claim decomposition.</div></div></div>';
        return;
      }
      row.innerHTML = agents.map(function (agent, index) {
        var element = findElement(state, agent.element_label);
        var thought = agent.thoughts.length ? agent.thoughts[agent.thoughts.length - 1].text : "";
        return '<div class="tree-agent-col">' +
          '<div class="tree-agent-card is-' + escapeHtml(agent.state) + '">' +
          '<div class="tree-agent-head"><span class="status-dot is-' + escapeHtml(agent.state) + '"></span>' +
          '<span class="tree-agent-id">agent_' + pad(index + 1) + '</span>' +
          '<span class="tree-agent-label">claim ' + escapeHtml(agent.element_label || "") + '</span></div>' +
          '<div class="tree-agent-text">' + escapeHtml(element ? element.text : "Waiting for element text.") + '</div>' +
          '<div class="tree-tools">' + renderTool("context", agent) + renderTool("retrieve", agent) + renderTool("analyze", agent) + '</div>' +
          '<div class="tree-thought">' + (thought ? '<span>' + escapeHtml(thought) + '</span>' : '<span class="tree-muted">' + thoughtPlaceholder(agent.state) + '</span>') +
          (agent.state === "running" ? '<span class="stream-caret"></span>' : '') + '</div>' +
          renderPatentContext(agent, element) + renderResult(agent) + '</div>' +
          renderHits(agent) + '</div>';
      }).join("");
    }

    function renderTool(name, agent) {
      var status = agent.tools[name] || "idle";
      var detail = agent.tools[name + "_detail"] || "";
      return '<div class="tree-tool is-' + escapeHtml(status) + '"><span class="status-dot is-' + escapeHtml(status) + '"></span>' +
        '<span>' + escapeHtml(name) + '</span>' +
        (detail ? '<span class="tree-tool-detail">' + escapeHtml(detail) + '</span>' : '') +
        (status === "running" ? '<span class="thinking-dots"><span></span><span></span><span></span></span>' : '') +
        '</div>';
    }

    function renderResult(agent) {
      if (!agent.confidence) {
        return "";
      }
      if (!agent.selected) {
        return '<div class="tree-result"><span class="conf is-low">no match</span></div>';
      }
      return '<div class="tree-result"><div class="tree-result-row"><span class="conf is-' + escapeHtml(agent.confidence) + '">' +
        escapeHtml(agent.confidence) + '</span><span class="tree-result-cite"><strong>' + escapeHtml(agent.selected.standard) +
        '</strong> ' + escapeHtml(agent.selected.section) + '</span></div><div class="tree-result-title">' +
        escapeHtml(agent.selected.title || "") + '</div></div>';
    }

    function renderPatentContext(agent, element) {
      var snippets = agent.patentContext && agent.patentContext.length ? agent.patentContext :
        (element && element.patentContext ? element.patentContext : []);
      if (!snippets.length) {
        return "";
      }
      return '<div class="tree-context"><div class="tree-context-label">Patent context</div>' +
        snippets.slice(0, 3).map(function (snippet) {
          return '<div class="tree-context-item"><strong>' + escapeHtml(snippet.location || snippet.section || "Patent") +
            '</strong><span>' + escapeHtml(shorten(snippet.text || "", 120)) + '</span></div>';
        }).join("") + '</div>';
    }

    function renderHits(agent) {
      if (!agent.hits.length) {
        return "";
      }
      return '<div class="tree-sub-edges"></div><div class="tree-hits">' + agent.hits.slice(0, 8).map(function (hit, index) {
        var selected = agent.selected && hit.section === agent.selected.section &&
          (hit.standard === agent.selected.standard ||
            String(hit.standard).indexOf(String(agent.selected.standard).replace("TS ", "")) !== -1 ||
            String(agent.selected.standard).indexOf(String(hit.standard).replace("TS ", "")) !== -1);
        return '<div class="tree-hit ' + (selected ? "is-selected" : "") + '"><span class="tree-hit-rank">' + (index + 1) +
          '</span><div class="tree-hit-body"><div class="tree-hit-cite"><strong>' + escapeHtml(hit.standard) + '</strong> ' +
          escapeHtml(hit.section) + '</div><div class="tree-hit-title">' + escapeHtml(hit.title || "") +
          '</div></div><span class="tree-hit-score">' + formatScore(hit.score) + '</span></div>';
      }).join("") + '</div>';
    }

    function renderEventStream(state, agents) {
      var items = [];
      agents.forEach(function (agent, index) {
        if (agent.state !== "queued") {
          items.push({ kind: "spawn", agent: index + 1, label: "spawned for claim " + agent.element_label });
        }
        agent.thoughts.forEach(function (thought) {
          items.push({ kind: "thought", agent: index + 1, label: thought.text });
        });
        if (agent.hits.length) {
          items.push({ kind: "retrieve", agent: index + 1, label: "retrieved " + agent.hits.length + " passages" });
        }
        if (agent.patentContext && agent.patentContext.length) {
          items.push({ kind: "context", agent: index + 1, label: "selected " + agent.patentContext.length + " patent snippets" });
        }
        if (agent.confidence) {
          items.push({ kind: "result", agent: index + 1, label: "result · " + agent.confidence + (agent.selected ? " · " + agent.selected.standard + " " + agent.selected.section : "") });
        }
      });
      document.getElementById("tree-event-count").textContent = String(items.length);
      document.getElementById("tree-events").innerHTML = items.length ? items.map(function (item) {
        return '<div class="tree-side-event"><span class="tree-side-event-kind is-' + escapeHtml(item.kind) + '">' +
          escapeHtml(item.kind) + '</span><span class="tree-side-event-label">agent_' + pad(item.agent) + ' · ' +
          escapeHtml(item.label) + '</span></div>';
      }).join("") : '<div class="tree-side-empty">Waiting for events...</div>';
    }

    function renderChart(state, agents) {
      document.getElementById("tree-chart-count").textContent = state.completedCount + "/" + state.totalCount;
      if (!state.elements.length) {
        document.getElementById("tree-chart").innerHTML = '<div class="tree-side-empty">Rows fill in as sub-agents return results.</div>';
        return;
      }
      document.getElementById("tree-chart").innerHTML = state.elements.map(function (element) {
        var agent = agents.find(function (item) { return item.element_label === element.label; });
        var has = agent && agent.confidence;
        var cite = '<span class="tree-muted">-</span>';
        if (has && agent.selected) {
          cite = '<span class="conf is-' + escapeHtml(agent.confidence) + '">' + escapeHtml(agent.confidence) + '</span>' +
            '<span class="tree-chart-citetext">' + escapeHtml(agent.selected.standard) + ' ' + escapeHtml(agent.selected.section) + '</span>';
        } else if (agent && agent.state === "running") {
          cite = '<span class="tree-muted">analyzing...</span>';
        } else if (has) {
          cite = '<span class="conf is-low">no match</span>';
        }
        return '<div class="tree-chart-row ' + (has ? "has-result" : "") + '"><div class="tree-chart-label">' +
          escapeHtml(element.label) + '</div><div class="tree-chart-text">' + escapeHtml(shorten(element.text, 82)) +
          '</div><div class="tree-chart-cite">' + cite + '</div></div>';
      }).join("");
    }

    function connectEvents(job) {
      resultUrl = job.result_url || "";
      if (window.EventSource && job.events_url) {
        var source = new EventSource(job.events_url);
        source.onmessage = function (message) {
          events.push(JSON.parse(message.data));
          cursor = events.length;
          render();
        };
        source.addEventListener("done", function (message) {
          source.close();
          var data = message.data ? JSON.parse(message.data) : {};
          if (data.status === "completed" && data.result_url) {
            showResultButton(data.result_url);
          } else if (data.status === "failed") {
            fail(data.error || "The chart could not be generated.");
          }
        });
        source.onerror = function () {
          source.close();
          pollEvents(job.events_poll_url);
        };
      } else {
        pollEvents(job.events_poll_url);
      }
    }

    function pollEvents(url) {
      if (!url) {
        fail("No event endpoint was returned.");
        return;
      }
      fetch(url + "?cursor=" + cursor, { headers: { "Accept": "application/json" } })
        .then(function (response) {
          if (!response.ok) {
            throw new Error("Unable to read orchestration events.");
          }
          return response.json();
        })
        .then(function (payload) {
          cursor = payload.cursor || cursor;
          (payload.events || []).forEach(function (event) { events.push(event); });
          render();
          if (payload.status === "completed" && payload.result_url) {
            showResultButton(payload.result_url);
          } else if (payload.status === "failed") {
            fail(payload.error || "The chart could not be generated.");
          } else {
            window.setTimeout(function () { pollEvents(url); }, 500);
          }
        })
        .catch(function (error) {
          fail(error.message || "Unable to read orchestration events.");
        });
    }

    function showResultButton(url) {
      resultUrl = url || resultUrl;
      if (resultLink && resultUrl) {
        resultLink.href = resultUrl;
        resultLink.classList.add("is-visible");
      }
      if (button) {
        button.disabled = false;
        button.textContent = "Generate Chart";
        button.removeAttribute("aria-busy");
      }
      form.removeAttribute("aria-busy");
      document.body.classList.remove("is-working");
    }

    function fail(message) {
      document.getElementById("tree-runstate").textContent = "Failed";
      document.getElementById("tree-runstate").classList.remove("is-done");
      document.getElementById("tree-events").innerHTML = '<div class="tree-side-empty">' + escapeHtml(message) + '</div>';
      if (button) {
        button.disabled = false;
        button.textContent = "Generate Chart";
        button.removeAttribute("aria-busy");
      }
      form.removeAttribute("aria-busy");
      document.body.classList.remove("is-working");
    }

    function agentSortKey(agentId) {
      var match = String(agentId).match(/(\\d+)$/);
      return match ? Number(match[1]) : 0;
    }

    function findElement(state, label) {
      return state.elements.find(function (element) { return element.label === label; });
    }

    function thoughtPlaceholder(state) {
      if (state === "queued") {
        return "Waiting...";
      }
      if (state === "completed") {
        return "Done.";
      }
      return "Thinking...";
    }

    function pad(value) {
      return String(value).padStart(2, "0");
    }

    function shorten(value, limit) {
      var text = String(value || "");
      return text.length > limit ? text.slice(0, limit - 1) + "..." : text;
    }

    function formatScore(value) {
      var number = Number(value);
      return Number.isFinite(number) ? number.toFixed(2) : "";
    }

    function escapeHtml(value) {
      return String(value == null ? "" : value)
        .replace(/&/g, "&amp;")
        .replace(/</g, "&lt;")
        .replace(/>/g, "&gt;")
        .replace(/"/g, "&quot;")
        .replace(/'/g, "&#039;");
    }

    if (standardChecks) {
      standardChecks.addEventListener("change", function (event) {
        if (event.target && event.target.name === "standard") {
          syncStandardChecks(event.target);
        }
      });
      syncStandardChecks(null);
    }

    form.addEventListener("submit", function (event) {
      event.preventDefault();
      events = [];
      cursor = 0;
      resultUrl = "";
      document.body.classList.add("is-working");
      form.setAttribute("aria-busy", "true");
      tree.setAttribute("aria-hidden", "false");
      if (resultLink) {
        resultLink.classList.remove("is-visible");
        resultLink.removeAttribute("href");
      }
      render();

      var payload = new FormData(form);
      payload.set("async", "1");

      if (button) {
        button.textContent = "Generating...";
        button.setAttribute("aria-busy", "true");
        button.disabled = true;
      }

      fetch(form.action, {
        method: "POST",
        headers: {
          "Accept": "application/json"
        },
        body: payload
      })
        .then(function (response) {
          if (!response.ok) {
            throw new Error("Unable to start generation.");
          }
          return response.json();
        })
        .then(connectEvents)
        .catch(function (error) {
          fail(error.message || "Unable to start generation.");
        });
    });
  }());"""


def _sample_patent_text() -> str:
    if EXAMPLE_PATENT.exists() and EXAMPLE_PATENT.stat().st_size > 0:
        return EXAMPLE_PATENT.read_text(encoding="utf-8")
    return SAMPLE_PATENT.read_text(encoding="utf-8")


def main() -> None:
    parser = argparse.ArgumentParser(description="Run the local claim charting demo server.")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8000)
    args = parser.parse_args()
    address = (args.host, args.port)
    httpd = ThreadingHTTPServer(address, DemoHandler)
    print(f"Patent Claim Charting Agent running at http://{address[0]}:{address[1]}")
    print("Press Ctrl+C to stop.")
    httpd.serve_forever()


if __name__ == "__main__":
    main()
