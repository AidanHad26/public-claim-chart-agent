# Patent Claim Charting Agent

An AI agent that maps **patent claims** to the **technical-standard passages**
that read on them, then assembles a reviewable **claim chart** — the core
artifact used in standards-essential patent (SEP) analysis and infringement
investigations.

Given a patent's claims, the agent decomposes each claim into elements,
retrieves the most relevant passages from a corpus of telecom standards (3GPP
LTE / 5G NR), runs a per-element analysis pass, and exports the result as
Markdown, HTML, and DOCX.

> **The LLM is a component. The system is everything around it.**
>
> This project deliberately leans on three pillars rather than a raw prompt:
>
> - **Retrieval (RAG)** — every citation comes from the *actual* 3GPP standards
>   in a local vector store, not from model memory. Real standards, not recall.
> - **Skill** — the attorney's claim-charting method is encoded as a versioned
>   playbook the agent reads on every run, so behavior is reusable and reviewable.
> - **Evaluation** — a deterministic grader scores output against attorney charts,
>   so improvements are measurable, not vibes.

The project ships in two modes:

- **Zero-setup web demo** — pure Python standard library, runs offline against a
  small bundled corpus. No API key, no `pip install`. Good for a 60-second look.
- **Production pipeline** — OpenAI embeddings for retrieval plus one LLM analysis
  call per claim element, run over real 3GPP specifications you supply locally.

<p align="center">
  <img src="agent-flow-ui/screenshots/canvas.png" alt="Agent flow canvas" width="720">
</p>

> 📄 **Reviewing my application?** A walkthrough slide deck — problem, RAG
> pipeline, skill design, architecture, and evaluation results — is here:
> **[Patent Claim Chart Agent — presentation (PDF)](docs/Patent_Claim_Chart_Agent.pdf)**.

---

## Quick start (zero-setup web demo)

Requires only **Python 3.10+**. No dependencies, no API key.

```bash
git clone https://github.com/AidanHad26/public-claim-chart-agent.git
cd public-claim-chart-agent

# Launch the web demo
PYTHONPATH=src python3 -m claim_chart_agent.app
```

Then open <http://127.0.0.1:8000> in your browser, paste patent text (or use the
sample pre-loaded in the form), pick a standard filter, and generate a chart.
Use `--port 8001` if `8000` is taken.

Prefer the command line? This generates a full chart from a bundled sample
patent and writes the outputs to `outputs/`:

```bash
PYTHONPATH=src python3 -m claim_chart_agent.cli \
  samples/lte_scheduling_patent.txt \
  --standard "3GPP TS 36.321"
```

That's the whole loop — decompose → retrieve → analyze → export — running on the
bundled, original sample corpus (`data/3gpp_lte_sample.jsonl`).

---

## How it works

The pipeline is a multi-agent design that fans out one agent per claim element
and fans back in through a coordinator:

1. **`ClaimDecomposer`** parses the claim into ordered rows (1.1, 1.2, 1.3 …),
   preserving claim numbering and element boundaries.
2. **Patent Context Agent** pulls the relevant snippets from the full patent for
   each element so the analysis has the patent's own framing.
3. **`HybridRetriever` (RAG)** retrieves the top-_k_ standard passages for each
   element from the vector store — the evidence the agent is allowed to cite.
4. **`ClaimElementAgent`** runs once per element — **retrieve → quote → rationale**
   — seeing only that element, its patent context, and its retrieved passages.
   This scoping is what keeps every chart row auditable.
5. **`CoordinatorAgent`** stitches the per-element results back into row order,
   merging evidence, alternatives, and confidence/review flags.
6. **Exporters** render the chart to Markdown, HTML, and DOCX, cited and ready
   for attorney review.

The demo path is deterministic and dependency-free so a reviewer always gets the
same output; the production path mirrors the same structure but uses real
embeddings and an LLM for evidence-grounded analysis.

---

## Retrieval-Augmented Generation (RAG)

Retrieval is the backbone of the system. A working set of 3GPP standards runs to
**thousands of pages** of dense technical text, and each claim element has to map
to the *exact* section that practices it — a needle in thousands of needles.
Asking a model to recall that from memory is how you get confident, wrong, or
unciteable answers. So the agent never relies on memory: it cites only what it
retrieves.

- **Local vector store** — `ingest.py` chunks the real 3GPP PDFs and stores them
  in a **SQLite** vector store with **OpenAI embeddings** (`vector_store.py`).
  Retrieval runs locally against your own ingested standards.
- **Hybrid retrieval** — `HybridRetriever` (`retrieval.py`) blends *semantic*
  similarity with *lexical / citation-style* matching (keyword cosine + character
  n-gram overlap), returning the top-_k_ candidate passages per claim element.
  For 3GPP work, exact section recall matters more than general topical
  similarity, so lexical signal is weighted heavily.
- **Evidence carries its citation** — every retrieved passage keeps its standard
  number, version, section, title, page, and quote text, so each chart row points
  back to a real, locatable source.
- **Explainable** — the web UI exposes the retrieval alternatives behind each row,
  so a reviewer can see *why* a passage was chosen and inspect the runners-up.

The zero-setup demo uses the same retriever over a small bundled corpus
(`data/3gpp_lte_sample.jsonl`) so you can watch RAG work with no API key; the
production path points the identical interface at OpenAI embeddings over the full
standards set.

---

## Skills — the attorney method as a versioned playbook

Domain expertise lives in a **skill**, not buried in prompt strings. The
claim-charting method an attorney would follow is written down as a reusable,
versioned playbook the agent loads on **every run**.

- **`skills/claim-charting/SKILL.md`** — the core methodology: how to decompose
  claims, treat attorney charts as positive labels, retrieve and quote evidence,
  analyze one element at a time, build the chart, and flag weak mappings for
  review instead of silently dropping them.
- **`skills/claim-charting/references/3gpp-lte-patterns.md`** — domain reference
  patterns for LTE charts (label schema, section-recall hints, example claim
  families).
- **`skills.py`** loads the skill at runtime into structured guidance —
  `system_guidance`, `retrieval_guidance`, and `coordinator_guidance` — that is
  injected into the LLM system prompt (`openai_api.py`), the retriever, and the
  coordinator respectively.

Because the method is a file rather than scattered prompt text, it can be edited,
diffed, and version-controlled like any other source — the same attorney playbook
drives generation *and* the evaluation rubric, keeping the two consistent.

---

## Project structure

```
claim-chart-agent/
├── src/claim_chart_agent/      # The package
│   ├── app.py                  # Web demo (stdlib http.server)
│   ├── cli.py                  # CLI entry point
│   ├── parser.py               # Claim decomposition
│   ├── patent_context.py       # Per-element patent context agent
│   ├── retrieval.py            # Hybrid (semantic + lexical) RAG retriever
│   ├── vector_store.py         # SQLite + OpenAI-embedding vector store
│   ├── ingest.py               # Chunk + embed 3GPP PDFs into the store
│   ├── skills.py               # Loads the claim-charting skill at runtime
│   ├── agents.py               # Element + coordinator agents
│   ├── openai_api.py           # OpenAI calls (stdlib urllib, no SDK)
│   ├── generate_production.py  # OpenAI-backed chart generation
│   ├── evaluate.py             # Retrieval/section-recall evaluation
│   └── exporters.py            # Markdown / HTML / DOCX export
├── skills/
│   └── claim-charting/
│       ├── SKILL.md            # Attorney claim-charting method (the playbook)
│       └── references/
│           └── 3gpp-lte-patterns.md   # LTE charting domain patterns
├── data/
│   ├── 3gpp_lte_sample.jsonl   # Bundled demo corpus (original paraphrases)
│   ├── example-patents/        # Public patent claim text (USPTO/EPO)
│   ├── example-labels/         # Attorney-style mapping labels for evaluation
│   └── standards/              # (You supply) real 3GPP PDFs — see its README
├── samples/                    # Sample patent input for the CLI/demo
├── agent-flow-ui/              # Frontend concept (React/JSX) for the agent flow
├── tests/                      # Unit tests
├── pyproject.toml              # Packaging + console-script entry points
└── requirements.txt            # Only pypdf (production PDF parsing)
```

---

## Production pipeline (OpenAI + real standards)

The production path runs the agent over real 3GPP specifications with OpenAI
embeddings and analysis.

**1. Install the one optional dependency (PDF parsing):**

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
```

**2. Provide an OpenAI API key:**

```bash
export OPENAI_API_KEY="sk-..."
```

You can instead copy `.env.example` to `.env` and put the key there; `.env` is
git-ignored. Override models with `CLAIM_CHART_EMBEDDING_MODEL` and
`CLAIM_CHART_LLM_MODEL` if desired.

**3. Add the standards.** The real 3GPP specs are copyrighted and are **not**
included in this repo. Download them for free from the official sources and drop
them in `data/standards/` — full instructions and the exact spec/version list are
in [`data/standards/README.md`](data/standards/README.md).

**4. Ingest the standards into a local vector store:**

```bash
PYTHONPATH=src .venv/bin/python -m claim_chart_agent.ingest \
  --standards-dir data/standards \
  --db data/claim_chart_vectors.sqlite3

# Verify PDF extraction without spending embedding tokens:
PYTHONPATH=src .venv/bin/python -m claim_chart_agent.ingest \
  --standards-dir data/standards --dry-run
```

**5. Generate an OpenAI-backed claim chart:**

```bash
PYTHONPATH=src .venv/bin/python -m claim_chart_agent.generate_production \
  data/example-patents/patent-claims-a.txt --standard "36.211"
```

---

## Evaluation

Quality is measured, not asserted. Each mapping is graded **0–3** against the
attorney's expected `(standard, section)` citation: **3 = exact** (same citation,
or matching table/figure/signal name, or high term overlap), **2 = equivalent**
(related parent/child section), **1 = partial** (same standard, no shared
section), **0 = mismatch**. Grading runs in two stages — a **deterministic** pass
that extracts standards, sections, and signal names and computes overlap with no
LLM, then an **LLM judge** that reads both evidence texts for any row not already
scored 3 and decides technical equivalence, logging its reasoning.

On the bundled evaluation set (3 patents, 11 attorney mappings), the agent matched
the attorney's exact citation **9 of 11** times, with a combined LLM-judged average
of **2.55 / 3** and net section match of **12 / 15**.

Run it yourself against the labeled charts in `data/example-labels/`:

```bash
PYTHONPATH=src .venv/bin/python -m claim_chart_agent.evaluate \
  --labels-dir data/example-labels \
  --db data/claim_chart_vectors.sqlite3 \
  --top-k 10
```

---

## Tests

```bash
PYTHONPATH=src python3 -m pytest -q
```

(No pytest installed? The suite also runs under the standard library:
`PYTHONPATH=src python3 -m unittest discover -s tests -v`.)

---

## Design notes

- **Light footprint.** The whole demo runs on the Python standard library; the
  only third-party package is `pypdf`, and only for production PDF parsing. Even
  the OpenAI calls use `urllib`, not the SDK — so there is nothing heavy to
  install and very little to break.
- **Auditability first.** Each claim element is analyzed in isolation with its
  own retrieved evidence, which makes every line of the chart traceable to the
  passage that produced it.
- **Same shape, two fidelities.** The deterministic demo and the LLM production
  path share the same agent structure, so the demo is an honest preview of the
  real system.

## Limitations & next steps

- Replace the paraphrased demo corpus with fully chunked standards plus clause
  metadata.
- Swap the hybrid retriever for a vector database plus BM25 or another keyword
  ranker.
- Add review states, confidence thresholds, and reviewer annotations.
- Add source-document citation links and richer upload handling.

## A note on copyrighted material

3GPP/ETSI specifications and any derived claim-chart PDFs are **not** included in
this repository. The bundled `data/3gpp_lte_sample.jsonl` is a small set of
original, paraphrased descriptions written for demonstration only — it is not a
substitute for licensed standard text. See
[`data/standards/README.md`](data/standards/README.md) to obtain the real specs
from their official, free sources.

## License

MIT — see [LICENSE](LICENSE).
