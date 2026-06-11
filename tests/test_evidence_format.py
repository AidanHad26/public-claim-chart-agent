from __future__ import annotations

import unittest

from claim_chart_agent.evidence_format import clean_standard_text, evidence_block_for_hit
from claim_chart_agent.exporters import chart_to_html
from claim_chart_agent.models import ClaimChart, ClaimElement, ElementAnalysis, ParsedPatent, RetrievalHit, StandardPassage


class EvidenceFormatTest(unittest.TestCase):
    def test_citation_includes_source_metadata(self) -> None:
        block = evidence_block_for_hit(_sample_hit())

        self.assertEqual(
            block.citation,
            "3GPP TS 36.213, v8.8.0, section 9.1.1, PDCCH Assignment Procedure, p. 65",
        )

    def test_clean_standard_text_removes_pdf_artifacts(self) -> None:
        messy = "The UE shall monitor • PDCCH candidates where kY ⎢⎥⋅+ ⎣⎦ and a−b ∈ set…"

        cleaned = clean_standard_text(messy)

        self.assertNotIn("•", cleaned)
        self.assertNotIn("⎢", cleaned)
        self.assertNotIn("⋅", cleaned)
        self.assertIn("PDCCH candidates", cleaned)
        self.assertIn("a-b", cleaned)

    def test_html_output_bolds_structured_citation(self) -> None:
        hit = _sample_hit()
        analysis = ElementAnalysis(
            element=ClaimElement(claim_number="1", element_label="1.1", text="monitoring PDCCH candidates"),
            selected_hit=hit,
            rationale="The section describes PDCCH monitoring.",
            confidence="high",
            needs_review=False,
        )
        chart = ClaimChart(
            patent=ParsedPatent(title="Demo", abstract="", elements=(analysis.element,)),
            target_standard="36.213",
            analyses=(analysis,),
        )

        html = chart_to_html(chart)

        self.assertIn("standard-citation", html)
        self.assertIn("3GPP TS 36.213, v8.8.0, section 9.1.1", html)
        self.assertIn("The UE shall monitor", html)


def _sample_hit() -> RetrievalHit:
    passage = StandardPassage(
        standard="3GPP TS 36.213",
        release="8.8.0",
        section="9.1.1",
        title="PDCCH Assignment Procedure",
        page=65,
        source_path="data/standards/3GPP TS 36.213 V8.8.0.pdf",
        text="9.1.1 PDCCH Assignment Procedure The UE shall monitor a set of PDCCH candidates.",
    )
    return RetrievalHit(
        passage=passage,
        score=0.9,
        keyword_score=0.8,
        semantic_score=0.7,
    )


if __name__ == "__main__":
    unittest.main()
