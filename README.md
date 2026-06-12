# Patent Claim Charting Agent

An AI agent that maps **patent claims** to the **technical-standard passages**
that read on them, then assembles a reviewable **claim chart** — the core
artifact used in standards-essential patent (SEP) analysis and infringement
investigations.

Given a patent's claims, the agent decomposes each claim into elements,
retrieves the most relevant passages from a corpus of telecom standards (3GPP
LTE / 5G NR), runs a per-element analysis pass, and exports the result as
Markdown, HTML, and DOCX.

The project ships in two modes:

- **Zero-setup web demo** — pure Python standard library, runs offline against a
  small bundled corpus. No API key, no `pip install`. Good for a 60-second look.
- **Production pipeline** — OpenAI embeddings for retrieval plus one LLM analysis
  call per claim element, run over real 3GPP specifications you supply locally.

<p align="center">
  <img src="agent-flow-ui/screenshots/canvas.png" alt="Agent flow canvas" width="720">
</p>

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

The pipeline is a small multi-agent design with clear separation of concerns:

1. **`ClaimDecomposer`** extracts the title, abstract, claims, and the individual
   elements within each claim.
2. **`HybridRetriever`** ranks standard passages for each element using keyword
   cosine similarity combined with character n-gram similarity (the production
   path swaps in OpenAI embeddings over a local SQLite vector store).
3. **`ClaimElementAgent`** analyzes one claim element at a time, seeing only that
   element, the abstract, and its retrieved passages — keeping each judgment
   scoped and auditable.
4. **`CoordinatorAgent`** assembles the ordered, element-by-element final chart.
5. **Exporters** render the chart to Markdown, HTML, and DOCX.

The demo path is deterministic and dependency-free so a reviewer always gets the
same output; the production path mirrors the same structure but uses real
embeddings and an LLM for evidence-grounded analysis.

---

## Project structure

```
claim-chart-agent/
├── src/claim_chart_agent/      # The package
│   ├── app.py                  # Web demo (stdlib http.server)
│   ├── cli.py                  # CLI entry point
│   ├── parser.py               # Claim decomposition
│   ├── retrieval.py            # Hybrid keyword/n-gram retriever
│   ├── agents.py               # Element + coordinator agents
│   ├── vector_store.py         # SQLite vector store (production)
│   ├── openai_api.py           # OpenAI calls (stdlib urllib, no SDK)
│   ├── ingest.py               # Standards ingestion CLI
│   ├── generate_production.py  # OpenAI-backed chart generation
│   ├── evaluate.py             # Retrieval evaluation vs. labeled charts
│   └── exporters.py            # Markdown / HTML / DOCX export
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

Retrieval quality is measured against attorney-style mapping labels in
`data/example-labels/` (which standards/sections a human mapped each claim to):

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
