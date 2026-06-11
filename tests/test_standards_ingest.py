from __future__ import annotations

import unittest
from pathlib import Path

from claim_chart_agent.standards_ingest import _standard_metadata


class StandardsIngestTest(unittest.TestCase):
    def test_parses_technical_standard_filename(self) -> None:
        standard, release = _standard_metadata(Path("Technical Standard 138 213 v15 9 0 for 8019332.pdf"))

        self.assertEqual(standard, "3GPP TS 38.213")
        self.assertEqual(release, "15.9.0")

    def test_parses_lte_technical_standard_filename(self) -> None:
        standard, release = _standard_metadata(Path("Technical Standard 136 212 v8 7 0.pdf"))

        self.assertEqual(standard, "3GPP TS 36.212")
        self.assertEqual(release, "8.7.0")


if __name__ == "__main__":
    unittest.main()
