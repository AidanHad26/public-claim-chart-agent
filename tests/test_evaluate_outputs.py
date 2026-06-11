from __future__ import annotations

import json
import tempfile
import unittest
import zipfile
from pathlib import Path

from claim_chart_agent.evaluate_outputs import (
    evaluate_output,
    extract_identifiers,
    load_ai_mappings,
    score_mapping,
)
from claim_chart_agent.evaluate_outputs import AiMapping, HumanMapping


class EvaluateOutputsTest(unittest.TestCase):
    def test_extracts_standard_sections_tables_and_ie(self) -> None:
        ids = extract_identifiers(
            "3GPP TS 36.213 §9.1.1 Table 9.1.1-1 and IE NeighCellConfig; see page 65"
        )

        self.assertIn(("36.213", "9.1.1"), ids.sections)
        self.assertIn("9.1.1-1", ids.tables)
        self.assertIn("NeighCellConfig", ids.ies)
        self.assertIn(65, ids.pages)

    def test_does_not_cross_pair_multiple_standards_and_sections(self) -> None:
        ids = extract_identifiers("3GPP TS 36.201 section 4 and 3GPP TS 36.213 section 9.1.1")

        self.assertIn(("36.201", "4"), ids.sections)
        self.assertIn(("36.213", "9.1.1"), ids.sections)
        self.assertNotIn(("36.201", "9.1.1"), ids.sections)
        self.assertNotIn(("36.213", "4"), ids.sections)

    def test_same_section_scores_exact(self) -> None:
        human = HumanMapping(
            elements=("1.2",),
            claim_text="receiving PDCCH control information",
            evidence_text="3GPP TS 36.213 section 9.1.1 PDCCH Assignment Procedure",
            identifiers=extract_identifiers("3GPP TS 36.213 section 9.1.1 PDCCH Assignment Procedure"),
        )
        ai = AiMapping(
            element="1.2",
            claim_text="1.2 receiving PDCCH control information",
            evidence_text="3GPP TS 36.213, 9.1.1 The UE shall monitor PDCCH candidates",
            identifiers=extract_identifiers("3GPP TS 36.213, 9.1.1 The UE shall monitor PDCCH candidates"),
        )

        result = score_mapping(human, ai)

        self.assertEqual(result.score, 3)
        self.assertEqual(result.label, "exact")

    def test_markdown_output_parser_reads_standard_evidence_column(self) -> None:
        markdown = """# Chart

| Claim Element | Patent Context Used | Standard Evidence | Rationale | Confidence |
| --- | --- | --- | --- | --- |
| 1.3: decoding PDCCH candidates | context | **3GPP TS 36.213, section 9.1.1, p. 65**<br>The UE shall monitor PDCCH candidates. | ignored | high |
"""
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "chart.md"
            path.write_text(markdown, encoding="utf-8")

            rows = load_ai_mappings(path)

        self.assertEqual(rows[0].element, "1.3")
        self.assertIn(("36.213", "9.1.1"), rows[0].identifiers.sections)

    def test_html_output_parser_reads_current_chart_table(self) -> None:
        html = """<table>
<thead><tr><th>Claim Element</th><th>Patent Context Used</th><th>Standard Evidence</th><th>Rationale</th></tr></thead>
<tbody><tr><td><strong>1.4</strong><br>modulo limitation</td><td>ctx</td>
<td><div class="standard-citation">3GPP TS 36.213, v8.8.0, section 9.1.1, p. 66</div><p>Table 9.1.1-1</p></td><td>ignored</td></tr></tbody>
</table>"""
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "chart.html"
            path.write_text(html, encoding="utf-8")

            rows = load_ai_mappings(path)

        self.assertEqual(rows[0].element, "1.4")
        self.assertIn(("36.213", "9.1.1"), rows[0].identifiers.sections)
        self.assertIn("9.1.1-1", rows[0].identifiers.tables)

    def test_docx_output_parser_reads_chart_table(self) -> None:
        document_xml = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body><w:tbl>
<w:tr><w:tc><w:p><w:r><w:t>Claim Element</w:t></w:r></w:p></w:tc><w:tc><w:p><w:r><w:t>Standard Evidence</w:t></w:r></w:p></w:tc></w:tr>
<w:tr><w:tc><w:p><w:r><w:t>1.5: CRS limitation</w:t></w:r></w:p></w:tc><w:tc><w:p><w:r><w:t>3GPP TS 36.211, section 6.10.1.2, p. 68</w:t></w:r></w:p><w:p><w:r><w:t>Mapping to resource elements</w:t></w:r></w:p></w:tc></w:tr>
</w:tbl></w:body></w:document>"""
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "chart.docx"
            with zipfile.ZipFile(path, "w") as archive:
                archive.writestr("word/document.xml", document_xml)

            rows = load_ai_mappings(path)

        self.assertEqual(rows[0].element, "1.5")
        self.assertIn(("36.211", "6.10.1.2"), rows[0].identifiers.sections)

    def test_integration_reports_missing_and_extra(self) -> None:
        labels = {
            "expected_mappings": [
                {
                    "elements": ["1.1"],
                    "claim_text": "monitor PDCCH",
                    "sections": [{"standard": "3GPP TS 36.213", "section": "9.1.1", "title": "PDCCH Assignment Procedure"}],
                },
                {
                    "elements": ["1.2"],
                    "claim_text": "neighbor information",
                    "sections": [{"standard": "3GPP TS 36.331", "section": "6.3.6", "title": "NeighCellConfig"}],
                },
            ]
        }
        markdown = """| Claim Element | Standard Evidence | Rationale | Confidence |
| --- | --- | --- | --- |
| 1.1: monitor PDCCH | 3GPP TS 36.213 section 9.1.1 The UE shall monitor PDCCH candidates | ignored | high |
| 1.9: extra row | 3GPP TS 36.211 section 6.10.1 Cell-specific reference signals | ignored | high |
"""
        with tempfile.TemporaryDirectory() as directory:
            label_path = Path(directory) / "labels.json"
            output_path = Path(directory) / "chart.md"
            label_path.write_text(json.dumps(labels), encoding="utf-8")
            output_path.write_text(markdown, encoding="utf-8")

            report = evaluate_output(label_path, output_path)

        self.assertEqual(report.rows[0].score, 3)
        self.assertEqual(report.rows[1].label, "missing")
        self.assertEqual(len(report.extras), 1)


if __name__ == "__main__":
    unittest.main()
