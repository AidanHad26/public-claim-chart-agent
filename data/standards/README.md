# Standards corpus (not included)

The production pipeline maps patent claims against real 3GPP telecom
specifications. Those specifications are copyrighted by 3GPP/ETSI, so they are
**not redistributed in this repository**. They are free to download for personal
and research use directly from the official sources below.

You only need these files for the **OpenAI-backed production pipeline**
(`ingest` + `generate_production`). The zero-setup web demo does **not** need
them — it ships with a small, original paraphrased sample corpus
(`data/3gpp_lte_sample.jsonl`).

## Specifications used

| Spec            | Version  | Release | Title (short)                                   |
|-----------------|----------|---------|-------------------------------------------------|
| 3GPP TS 36.201  | V8.3.0   | Rel-8   | LTE physical layer — general description        |
| 3GPP TS 36.211  | V8.7.0   | Rel-8   | LTE physical channels and modulation            |
| 3GPP TS 36.212  | V8.7.0   | Rel-8   | LTE multiplexing and channel coding             |
| 3GPP TS 36.213  | V8.8.0   | Rel-8   | LTE physical layer procedures                   |
| 3GPP TS 36.331  | V8.6.0   | Rel-8   | LTE Radio Resource Control (RRC)                |
| 3GPP TS 38.211  | V15.8.0  | Rel-15  | 5G NR physical channels and modulation          |
| 3GPP TS 38.213  | V15.9.0  | Rel-15  | 5G NR physical layer procedures for control     |

## Where to download

**Option A — ETSI (easiest, direct PDF).**
Go to the ETSI standards search at <https://www.etsi.org/standards-search> and
search for the ETSI mirror number. ETSI mirrors 3GPP specs with a `1` prefix:

- `3GPP TS 36.xxx` → search **ETSI TS 136 xxx** (LTE)
- `3GPP TS 38.xxx` → search **ETSI TS 138 xxx** (5G NR)

Pick the exact version from the table above and download the PDF. ETSI download
is free (you may be asked to accept terms).

**Option B — 3GPP archive (zipped DOC/PDF).**
Each spec has a version archive folder following this pattern:

```
https://www.3gpp.org/ftp/Specs/archive/<series>_series/<spec>/
```

For example:

- 36.211 → <https://www.3gpp.org/ftp/Specs/archive/36_series/36.211/>
- 36.213 → <https://www.3gpp.org/ftp/Specs/archive/36_series/36.213/>
- 38.211 → <https://www.3gpp.org/ftp/Specs/archive/38_series/38.211/>

Open the folder, download the zip whose version matches the table, and extract
the document. Convert to PDF if the archive provides a `.doc`/`.docx`.

## Where to put the files

Place the downloaded PDFs in this folder (`data/standards/`) and name them so the
ingester can detect the spec number and version automatically. The cleanest
naming convention is:

```
3GPP TS <number> V<version>.pdf
```

So this folder should end up looking like:

```
data/standards/
  3GPP TS 36.201 V8.3.0.pdf
  3GPP TS 36.211 V8.7.0.pdf
  3GPP TS 36.212 V8.7.0.pdf
  3GPP TS 36.213 V8.8.0.pdf
  3GPP TS 36.331 V8.6.0.pdf
  3GPP TS 38.211 V15.8.0.pdf
  3GPP TS 38.213 V15.9.0.pdf
```

The filename parser (`src/claim_chart_agent/standards_ingest.py`) reads the spec
number and version straight from the filename, so matching this pattern matters.
You do not need every spec — ingest whatever subset you have, and filter with the
`--standard` flag at generation time.

## Then ingest

```bash
PYTHONPATH=src .venv/bin/python -m claim_chart_agent.ingest \
  --standards-dir data/standards \
  --db data/claim_chart_vectors.sqlite3
```
