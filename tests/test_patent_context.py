from __future__ import annotations

import unittest

from claim_chart_agent.parser import parse_patent
from claim_chart_agent.patent_context import build_context_map


class PatentContextAgentTest(unittest.TestCase):
    def test_selects_relevant_description_for_element(self) -> None:
        patent_text = """
Title: Reference Signal Patent

Abstract
A wireless device receives cell-specific reference signals.

Background
Generic cellular systems transmit many types of signals.

Detailed Description
In one embodiment, a base station transmits cell-specific reference signals on
resource elements for antenna ports. The reference signal pattern identifies
resource element locations in a downlink slot.

Claims
1. A method comprising receiving a cell-specific reference signal on a resource element.
"""
        patent = parse_patent(patent_text)

        context_by_element = build_context_map(patent_text, patent)

        snippets = context_by_element["1.1"]
        self.assertTrue(snippets)
        combined = " ".join(snippet.text for snippet in snippets).lower()
        self.assertIn("cell-specific reference signals", combined)
        self.assertTrue(any("reference" in snippet.matched_terms for snippet in snippets))

    def test_claim_only_text_still_returns_context(self) -> None:
        patent_text = "1. A method comprising monitoring a physical downlink control channel search space."
        patent = parse_patent(patent_text)

        context_by_element = build_context_map(patent_text, patent)

        self.assertIn("1.1", context_by_element)
        self.assertIsInstance(context_by_element["1.1"], tuple)


if __name__ == "__main__":
    unittest.main()
