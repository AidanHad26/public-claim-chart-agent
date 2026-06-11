from __future__ import annotations

import json
import os
import time
from pathlib import Path
import urllib.error
import urllib.request
from typing import Any


OPENAI_API_BASE = "https://api.openai.com/v1"
DEFAULT_EMBEDDING_MODEL = "text-embedding-3-small"
DEFAULT_LLM_MODEL = "gpt-5-mini"


class OpenAIConfigError(RuntimeError):
    pass


def require_api_key() -> str:
    _load_dotenv()
    key = os.environ.get("OPENAI_API_KEY", "").strip()
    if not key:
        raise OpenAIConfigError(
            "OPENAI_API_KEY is not set. Export your OpenAI API key before running ingestion or LLM analysis."
        )
    return key


def has_api_key() -> bool:
    _load_dotenv()
    return bool(os.environ.get("OPENAI_API_KEY", "").strip())


def _load_dotenv() -> None:
    env_path = Path(".env")
    if not env_path.exists():
        return
    for line in env_path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        if key and key not in os.environ:
            os.environ[key] = value


def embed_texts(texts: list[str], model: str | None = None) -> list[list[float]]:
    if not texts:
        return []
    payload = {
        "model": model or os.environ.get("CLAIM_CHART_EMBEDDING_MODEL", DEFAULT_EMBEDDING_MODEL),
        "input": texts,
    }
    data = _post_json("/embeddings", payload)
    return [item["embedding"] for item in data["data"]]


def analyze_claim_element(
    *,
    claim_element: str,
    patent_abstract: str,
    patent_context_snippets: list[dict[str, Any]] | None = None,
    passages: list[dict[str, Any]],
    chart_example_notes: str = "",
    skill_guidance: str = "",
    model: str | None = None,
) -> dict[str, Any]:
    schema = {
        "type": "object",
        "additionalProperties": False,
        "required": [
            "matched",
            "standard",
            "section",
            "quoted_evidence",
            "analysis",
            "confidence",
            "needs_attorney_review",
        ],
        "properties": {
            "matched": {"type": "boolean"},
            "standard": {"type": "string"},
            "section": {"type": "string"},
            "quoted_evidence": {"type": "string"},
            "analysis": {"type": "string"},
            "confidence": {"type": "string", "enum": ["high", "medium", "low"]},
            "needs_attorney_review": {"type": "boolean"},
        },
    }
    prompt = {
        "claim_element": claim_element,
        "patent_abstract": patent_abstract,
        "patent_context_snippets": patent_context_snippets or [],
        "retrieved_standard_passages": passages,
        "chart_style_notes": chart_example_notes,
        "runtime_skill_guidance": skill_guidance,
    }
    system_prompt = (
        "You are a patent claim charting assistant. Map the claim element to the "
        "best 3GPP standard passage only when the passage actually teaches or "
        "practices the element. Use exact quoted evidence from the provided passages. "
        "Use patent context snippets only to understand terminology, embodiments, "
        "and claim meaning; never cite patent context as standard evidence. "
        "Use the passage metadata to identify source standard, release, section, title, and page; "
        "the final chart exporter will format the citation block. "
        "Every quote or reference text must state the source standard and section, "
        "even if the quote starts mid-clause. If evidence is distributed across "
        "multiple sections, identify each source standard and section separately. "
        "If the evidence is weak, set matched=false or confidence=low. Return JSON."
    )
    if skill_guidance:
        system_prompt += "\n\nApply this runtime skill guidance:\n" + skill_guidance
    payload = {
        "model": model or os.environ.get("CLAIM_CHART_LLM_MODEL", DEFAULT_LLM_MODEL),
        "input": [
            {
                "role": "system",
                "content": system_prompt,
            },
            {"role": "user", "content": json.dumps(prompt, ensure_ascii=False)},
        ],
        "text": {
            "format": {
                "type": "json_schema",
                "name": "claim_element_analysis",
                "strict": True,
                "schema": schema,
            }
        },
    }
    data = _post_json("/responses", payload)
    text = _extract_response_text(data)
    try:
        return json.loads(text)
    except json.JSONDecodeError as exc:
        raise RuntimeError(f"OpenAI response was not valid JSON: {text[:500]}") from exc


def judge_evidence_equivalence(
    *,
    claim_element: str,
    human_evidence: dict[str, Any],
    ai_evidence: dict[str, Any],
    model: str | None = None,
) -> dict[str, Any]:
    schema = {
        "type": "object",
        "additionalProperties": False,
        "required": ["score", "label", "reason"],
        "properties": {
            "score": {"type": "integer", "enum": [0, 1, 2, 3]},
            "label": {"type": "string", "enum": ["exact", "equivalent", "partial", "mismatch"]},
            "reason": {"type": "string"},
        },
    }
    prompt = {
        "claim_element": claim_element,
        "human_standard_evidence": human_evidence,
        "ai_standard_evidence": ai_evidence,
        "rubric": {
            "3": "Same standard excerpt or same standard section/figure/table/IE.",
            "2": "Different excerpt, but same standard feature or technical mechanism.",
            "1": "Same broad standard area or topic, but weaker/different evidence.",
            "0": "Missing, irrelevant, or different evidence.",
        },
    }
    payload = {
        "model": model or os.environ.get("CLAIM_CHART_LLM_MODEL", DEFAULT_LLM_MODEL),
        "input": [
            {
                "role": "system",
                "content": (
                    "You evaluate patent claim chart mappings. Compare only whether the human and AI "
                    "standard excerpts are technically equivalent evidence for the same claim element. "
                    "Ignore rationale quality, confidence labels, prose style, and legal persuasiveness. Return JSON."
                ),
            },
            {"role": "user", "content": json.dumps(prompt, ensure_ascii=False)},
        ],
        "text": {
            "format": {
                "type": "json_schema",
                "name": "evidence_equivalence_judgment",
                "strict": True,
                "schema": schema,
            }
        },
    }
    data = _post_json("/responses", payload)
    text = _extract_response_text(data)
    try:
        return json.loads(text)
    except json.JSONDecodeError as exc:
        raise RuntimeError(f"OpenAI equivalence response was not valid JSON: {text[:500]}") from exc


def _post_json(path: str, payload: dict[str, Any]) -> dict[str, Any]:
    api_key = require_api_key()
    body = json.dumps(payload).encode("utf-8")
    last_error: Exception | None = None
    for attempt in range(4):
        request = urllib.request.Request(
            OPENAI_API_BASE + path,
            data=body,
            headers={
                "Authorization": f"Bearer {api_key}",
                "Content-Type": "application/json",
            },
            method="POST",
        )
        try:
            with urllib.request.urlopen(request, timeout=120) as response:
                return json.loads(response.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode("utf-8", errors="replace")
            if exc.code not in {408, 409, 429, 500, 502, 503, 504} or attempt == 3:
                raise RuntimeError(f"OpenAI API request failed: HTTP {exc.code}: {detail}") from exc
            last_error = exc
        except urllib.error.URLError as exc:
            if attempt == 3:
                raise
            last_error = exc
        time.sleep(2**attempt)
    raise RuntimeError(f"OpenAI API request failed after retries: {last_error}")


def _extract_response_text(response: dict[str, Any]) -> str:
    if "output_text" in response:
        return str(response["output_text"])
    for item in response.get("output", []):
        for content in item.get("content", []):
            if content.get("type") in {"output_text", "text"} and "text" in content:
                return str(content["text"])
    raise RuntimeError(f"OpenAI response did not contain output text: {response}")
