from __future__ import annotations

import html
import zipfile
from pathlib import Path
from xml.sax.saxutils import escape

from .evidence_format import EvidenceBlock, evidence_block_for_analysis
from .models import ClaimChart


def chart_to_markdown(chart: ClaimChart) -> str:
    rows = [
        f"# Claim Chart: {chart.patent.title}",
        "",
        f"Target standard: {chart.target_standard}",
        "",
    ]
    if chart.patent.abstract:
        rows.extend(["## Patent Abstract", chart.patent.abstract, ""])

    rows.extend(
        [
            "## Chart",
            "",
            "| Claim Element | Patent Context Used | Standard Evidence | Rationale | Confidence |",
            "| --- | --- | --- | --- | --- |",
        ]
    )
    for analysis in chart.analyses:
        evidence = evidence_block_for_analysis(analysis)
        confidence = analysis.confidence
        if analysis.needs_review:
            confidence += " - attorney review"
        rows.append(
            "| "
            + " | ".join(
                [
                    _md_cell(f"{analysis.element.element_label}: {analysis.element.text}"),
                    _md_cell(_patent_context_text(analysis)),
                    _md_cell(_standard_evidence_markdown(evidence)),
                    _md_cell(analysis.rationale),
                    _md_cell(confidence),
                ]
            )
            + " |"
        )
    return "\n".join(rows) + "\n"


def chart_to_html(chart: ClaimChart) -> str:
    body_rows = []
    for analysis in chart.analyses:
        evidence = evidence_block_for_analysis(analysis)
        review_class = " review" if analysis.needs_review else ""
        body_rows.append(
            "<tr>"
            f"<td><strong>{html.escape(analysis.element.element_label)}</strong><br>{html.escape(analysis.element.text)}</td>"
            f"<td>{_patent_context_html(analysis)}</td>"
            f"<td>{_standard_evidence_html(evidence)}</td>"
            f"<td>{html.escape(analysis.rationale)}</td>"
            f"<td class=\"confidence{review_class}\">{html.escape(analysis.confidence)}</td>"
            "</tr>"
        )

    abstract = ""
    if chart.patent.abstract:
        abstract = f"<section><h2>Patent Abstract</h2><p>{html.escape(chart.patent.abstract)}</p></section>"

    return f"""<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>Claim Chart - {html.escape(chart.patent.title)}</title>
  <style>
    :root {{
      color-scheme: light;
      --ink: #1d2329;
      --muted: #5f6972;
      --line: #d9dee3;
      --paper: #ffffff;
      --band: #f5f7f8;
      --accent: #146c5f;
      --warn: #a15c00;
    }}
    body {{
      margin: 0;
      font-family: Inter, ui-sans-serif, system-ui, -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif;
      color: var(--ink);
      background: var(--band);
    }}
    main {{
      max-width: 1180px;
      margin: 0 auto;
      padding: 32px 20px 48px;
    }}
    header {{
      margin-bottom: 22px;
    }}
    h1 {{
      margin: 0 0 8px;
      font-size: clamp(28px, 4vw, 42px);
      line-height: 1.08;
      letter-spacing: 0;
    }}
    h2 {{
      margin: 28px 0 10px;
      font-size: 18px;
    }}
    p {{
      line-height: 1.55;
      color: var(--muted);
    }}
    table {{
      width: 100%;
      border-collapse: collapse;
      background: var(--paper);
      border: 1px solid var(--line);
      table-layout: fixed;
    }}
    th, td {{
      border: 1px solid var(--line);
      padding: 12px;
      vertical-align: top;
      line-height: 1.45;
      overflow-wrap: anywhere;
    }}
    th {{
      background: #ebf1ef;
      text-align: left;
      font-size: 13px;
      text-transform: uppercase;
      color: #32413e;
    }}
    .confidence {{
      color: var(--accent);
      font-weight: 700;
      text-transform: uppercase;
      font-size: 13px;
    }}
    .confidence.review {{
      color: var(--warn);
    }}
    .actions {{
      display: flex;
      gap: 10px;
      flex-wrap: wrap;
      margin: 18px 0 26px;
    }}
    .actions a {{
      color: white;
      background: var(--accent);
      border-radius: 6px;
      padding: 9px 12px;
      text-decoration: none;
      font-weight: 700;
      font-size: 14px;
    }}
    .patent-context {{
      margin: 0;
      padding-left: 18px;
    }}
    .patent-context li + li {{
      margin-top: 10px;
    }}
    .patent-context small {{
      color: var(--muted);
    }}
    .standard-evidence {{
      display: grid;
      gap: 8px;
    }}
    .standard-citation {{
      color: var(--ink);
      font-weight: 800;
      line-height: 1.35;
    }}
    .standard-excerpt {{
      margin: 0;
      color: #2f383d;
      white-space: pre-wrap;
      overflow-wrap: anywhere;
    }}
    .standard-excerpt.no-source {{
      color: var(--muted);
      font-style: italic;
    }}
    @media (max-width: 760px) {{
      table, thead, tbody, tr, th, td {{
        display: block;
      }}
      thead {{
        display: none;
      }}
      tr {{
        border-bottom: 3px solid var(--line);
      }}
      td {{
        border-left: 0;
        border-right: 0;
      }}
    }}
  </style>
</head>
<body>
  <main>
    <header>
      <h1>{html.escape(chart.patent.title)}</h1>
      <p>Target standard: {html.escape(chart.target_standard)}</p>
    </header>
    {abstract}
    <section>
      <h2>Claim Chart</h2>
      <table>
        <thead>
          <tr>
            <th>Claim Element</th>
            <th>Patent Context Used</th>
            <th>Standard Evidence</th>
            <th>Agent Rationale</th>
            <th>Confidence</th>
          </tr>
        </thead>
        <tbody>
          {''.join(body_rows)}
        </tbody>
      </table>
    </section>
  </main>
</body>
</html>
"""


def write_docx(chart: ClaimChart, path: Path) -> None:
    document_xml = _document_xml(chart)
    content_types = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">
  <Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>
  <Default Extension="xml" ContentType="application/xml"/>
  <Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>
</Types>
"""
    rels = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
  <Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/>
</Relationships>
"""
    word_rels = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"/>
"""
    with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("[Content_Types].xml", content_types)
        archive.writestr("_rels/.rels", rels)
        archive.writestr("word/_rels/document.xml.rels", word_rels)
        archive.writestr("word/document.xml", document_xml)


def _document_xml(chart: ClaimChart) -> str:
    paragraphs = [
        _paragraph(f"Claim Chart: {chart.patent.title}", bold=True, size=32),
        _paragraph(f"Target standard: {chart.target_standard}", size=22),
    ]
    if chart.patent.abstract:
        paragraphs.extend([
            _paragraph("Patent Abstract", bold=True, size=26),
            _paragraph(chart.patent.abstract),
        ])

    table_rows = [
        _table_row(
            ["Claim Element", "Patent Context Used", "Standard Evidence", "Agent Rationale", "Confidence"],
            header=True,
        )
    ]
    for analysis in chart.analyses:
        evidence = evidence_block_for_analysis(analysis)
        confidence = analysis.confidence
        if analysis.needs_review:
            confidence += " - attorney review"
        table_rows.append(_analysis_table_row(analysis, evidence, confidence))

    body = "".join(paragraphs) + _table("".join(table_rows))
    return f"""<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">
  <w:body>
    {body}
    <w:sectPr>
      <w:pgSz w:w="12240" w:h="15840"/>
      <w:pgMar w:top="720" w:right="720" w:bottom="720" w:left="720" w:header="720" w:footer="720" w:gutter="0"/>
    </w:sectPr>
  </w:body>
</w:document>
"""


def _paragraph(text: str, bold: bool = False, size: int = 22) -> str:
    bold_xml = "<w:b/>" if bold else ""
    return (
        "<w:p><w:r><w:rPr>"
        f"{bold_xml}<w:sz w:val=\"{size}\"/>"
        f"</w:rPr><w:t xml:space=\"preserve\">{escape(text)}</w:t></w:r></w:p>"
    )


def _table(rows: str) -> str:
    return (
        "<w:tbl>"
        "<w:tblPr><w:tblW w:w=\"0\" w:type=\"auto\"/><w:tblBorders>"
        "<w:top w:val=\"single\" w:sz=\"4\" w:space=\"0\" w:color=\"D9DEE3\"/>"
        "<w:left w:val=\"single\" w:sz=\"4\" w:space=\"0\" w:color=\"D9DEE3\"/>"
        "<w:bottom w:val=\"single\" w:sz=\"4\" w:space=\"0\" w:color=\"D9DEE3\"/>"
        "<w:right w:val=\"single\" w:sz=\"4\" w:space=\"0\" w:color=\"D9DEE3\"/>"
        "<w:insideH w:val=\"single\" w:sz=\"4\" w:space=\"0\" w:color=\"D9DEE3\"/>"
        "<w:insideV w:val=\"single\" w:sz=\"4\" w:space=\"0\" w:color=\"D9DEE3\"/>"
        "</w:tblBorders></w:tblPr>"
        f"{rows}</w:tbl>"
    )


def _table_row(cells: list[str], header: bool = False) -> str:
    return "<w:tr>" + "".join(_table_cell(cell, header=header) for cell in cells) + "</w:tr>"


def _analysis_table_row(analysis, evidence: EvidenceBlock, confidence: str) -> str:
    return (
        "<w:tr>"
        + _table_cell(f"{analysis.element.element_label}: {analysis.element.text}")
        + _table_cell(_patent_context_text(analysis))
        + _standard_evidence_table_cell(evidence)
        + _table_cell(analysis.rationale)
        + _table_cell(confidence)
        + "</w:tr>"
    )


def _table_cell(text: str, header: bool = False) -> str:
    shading = '<w:shd w:fill="EBF1EF"/>' if header else ""
    bold = "<w:b/>" if header else ""
    return (
        "<w:tc>"
        f"<w:tcPr><w:tcW w:w=\"2400\" w:type=\"dxa\"/>{shading}</w:tcPr>"
        f"<w:p><w:r><w:rPr>{bold}<w:sz w:val=\"20\"/></w:rPr>"
        f"<w:t xml:space=\"preserve\">{escape(text)}</w:t></w:r></w:p>"
        "</w:tc>"
    )


def _standard_evidence_table_cell(evidence: EvidenceBlock) -> str:
    paragraphs = [_docx_paragraph(evidence.citation, bold=True)]
    for line in _evidence_lines(evidence.excerpt):
        paragraphs.append(_docx_paragraph(line))
    return (
        "<w:tc>"
        "<w:tcPr><w:tcW w:w=\"2400\" w:type=\"dxa\"/></w:tcPr>"
        + "".join(paragraphs)
        + "</w:tc>"
    )


def _docx_paragraph(text: str, bold: bool = False) -> str:
    bold_xml = "<w:b/>" if bold else ""
    return (
        "<w:p><w:r><w:rPr>"
        f"{bold_xml}<w:sz w:val=\"20\"/>"
        f"</w:rPr><w:t xml:space=\"preserve\">{escape(text)}</w:t></w:r></w:p>"
    )


def _md_cell(value: str) -> str:
    return value.replace("|", "\\|").replace("\n", "<br>")


def _standard_evidence_markdown(evidence: EvidenceBlock) -> str:
    return f"**{evidence.citation}**\n{evidence.excerpt}"


def _standard_evidence_html(evidence: EvidenceBlock) -> str:
    source_class = "" if evidence.has_source else " no-source"
    return (
        "<div class=\"standard-evidence\">"
        f"<div class=\"standard-citation\">{html.escape(evidence.citation)}</div>"
        f"<p class=\"standard-excerpt{source_class}\">{html.escape(evidence.excerpt)}</p>"
        "</div>"
    )


def _evidence_lines(excerpt: str) -> list[str]:
    lines = [line.strip() for line in excerpt.splitlines() if line.strip()]
    return lines or [excerpt]


def _patent_context_text(analysis) -> str:
    if not analysis.patent_context:
        return "No additional patent context selected."
    rows = []
    for snippet in analysis.patent_context:
        terms = ", ".join(snippet.matched_terms[:6])
        term_text = f" Matched terms: {terms}." if terms else ""
        rows.append(f"{snippet.location}: {snippet.text}{term_text}")
    return "\n".join(rows)


def _patent_context_html(analysis) -> str:
    if not analysis.patent_context:
        return html.escape("No additional patent context selected.")
    items = []
    for snippet in analysis.patent_context:
        terms = ", ".join(snippet.matched_terms[:6])
        term_text = f" Matched terms: {terms}." if terms else ""
        items.append(
            "<li>"
            f"<strong>{html.escape(snippet.location)}</strong><br>"
            f"{html.escape(snippet.text)}"
            f"<br><small>{html.escape(term_text.strip())}</small>"
            "</li>"
        )
    return "<ul class=\"patent-context\">" + "".join(items) + "</ul>"
