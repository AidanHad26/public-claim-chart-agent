---
name: claim-charting
description: Use when creating, reviewing, evaluating, or improving patent claim charts that map patent claim elements to standards passages, especially 3GPP/LTE standards; includes claim decomposition, attorney-chart label handling, RAG evidence selection, confidence/review flagging, and DOCX/HTML chart output workflows.
---

# Claim Charting

Use this skill for patent claim charting tasks: parsing claims into elements, retrieving standard passages, comparing claim limitations to evidence, drafting chart rows, evaluating generated charts against attorney examples, or improving a claim-charting agent.

## Core Workflow

1. **Identify Inputs**
   - Patent claim text or patent PDF.
   - Target standard(s), version(s), and release(s).
   - Example attorney claim charts, if available.
   - Existing label files, if available.

2. **Parse Claims**
   - Preserve claim numbering and element labels.
   - Split independent claims by semicolon, `wherein`, and explicit element markers.
   - Keep dependent/contextual phrases with the limitation they modify when the source chart groups them.
   - Do not over-split attorney-grouped rows solely because punctuation permits it.

3. **Treat Attorney Charts as Positive Labels**
   - Attorney-selected mappings are expected citation targets, not confidence labels.
   - Use `mapping_type: "positive"` and `attorney_confidence: "not_provided"` unless the chart expressly says weak/questionable.
   - Preserve chart row grouping in labels, even if the parser creates smaller elements.

4. **Retrieve Evidence**
   - Prefer hybrid retrieval: semantic embeddings plus lexical/technical term overlap.
   - Return multiple candidate passages per claim element.
   - Include standard metadata: standard number, version, section, title, page, and quote text.
   - For 3GPP charts, exact section recall matters more than general topical similarity.

5. **Analyze One Element at a Time**
   - Give the LLM only the element, patent abstract/context, and retrieved passages.
   - Require exact quoted evidence from retrieved passages.
   - Require a direct limitation-by-limitation rationale.
   - If evidence is distributed across clauses, state which limitation each clause supports.
   - If evidence is only inferential, mark for attorney review.

6. **Build the Chart**
   - Columns should include: claim element, standard evidence, rationale/analysis, confidence/review flag.
   - Cite standard section numbers visibly.
   - Every evidence quote must identify its source standard and section, even if the quote starts mid-clause or the surrounding chart already mentions the standard.
   - Use exact quotes for evidence, not paraphrase alone.
   - Keep weak or missing mappings in the chart with clear review flags instead of silently omitting them.

7. **Evaluate**
   - Measure retrieval before judging generation:
     - expected section recall@5 / recall@10
     - rank of first attorney-used section
     - missing standard/section patterns
   - Then evaluate generated output:
     - cited section matches attorney labels
     - quote came from cited section
     - rationale covers all claim limitations
     - confidence/review flag is justified

## Confidence Policy

Confidence is an agent output, not attorney ground truth.

- **High**: retrieved evidence directly teaches all material limitations; citation is specific; little legal inference.
- **Medium**: evidence is plausible but distributed, implicit, or depends on claim construction.
- **Low**: evidence misses a material limitation, is only loosely related, or the agent says `matched=false`.
- **Attorney review**: mark true for all medium/low rows and for high rows involving legal inference or multi-section synthesis.

When evaluating against attorney charts, a disagreement is not automatically a failure. First ask:

- Did retrieval find the attorney-used section?
- Did the agent quote the right text?
- Is the agent being too conservative?
- Is the attorney chart relying on implicit implementation knowledge?

## 3GPP/LTE Patterns From Current Examples

For detailed patterns from examples A/B/C, read `references/3gpp-lte-patterns.md` only when needed.

Common current mappings:

- CRS/reference-signal physical structure: `3GPP TS 36.211` sections `6.10.1`, `6.10.1.2`, often with frame structure sections `4`, `4.1`, `4.2`.
- Neighbor-cell information: `3GPP TS 36.331` sections `4.4`, `5.2.1.1`, `6.3.1`, `6.3.6 NeighCellConfig`.
- PDCCH/CCE/search-space procedure: `3GPP TS 36.213` sections `9`, `9.1`, `9.1.1`, sometimes with `3GPP TS 36.211` PDCCH/CCE definitions.
- LTE physical-layer context: `3GPP TS 36.201` sections `1`, `4`, `4.1.1`.

## Guardrails

- Do not invent standard passages or section numbers.
- Never provide reference text without saying which standard and section it came from.
- Do not treat attorney examples as proof of universal confidence.
- Do not hard-code mappings to one patent; encode general retrieval patterns.
- Do not collapse legal analysis into semantic similarity alone.
- Always make uncertainty visible for attorney review.
