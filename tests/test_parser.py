from __future__ import annotations

import unittest

from claim_chart_agent.parser import parse_patent


PDCCH_CLAIM = """1: A method for decoding control information by a User Equipment (UE), the method comprising:
1.1: receiving a Physical Downlink Control Channel (PDCCH) from a base station at subframe k;
1.2: decoding a set of PDCCH candidates within a search space of the PDCCH at the subframe k, wherein each of the set of PDCCH candidates comprises 'L' control channel elements (CCEs);
1.3: wherein the 'L' CCEs corresponding to a specific PDCCH candidate among the set of PDCCH candidates of the search space at the subframe k are contiguously located from a position given by using a variable of Yk for the subframe k and a modulo 'C' operation, wherein 'C' is determined as 'floor(N/L)', wherein 'N' represents a total number of CCEs in the subframe k;
1.4: wherein Yk is defined by: Yk = (A*Yk-1) mod D, wherein A and D are predetermined constant values."""


class PatentParserTest(unittest.TestCase):
    def test_preserves_user_supplied_colon_labels(self) -> None:
        patent = parse_patent(PDCCH_CLAIM)

        self.assertEqual(["1", "1.1", "1.2", "1.3", "1.4"], [element.element_label for element in patent.elements])
        self.assertEqual(5, len(patent.elements))
        self.assertTrue(patent.elements[0].text.startswith("A method for decoding control information"))
        self.assertNotIn("1.1:", patent.elements[1].text)
        self.assertIn("wherein 'C' is determined", patent.elements[3].text)
        self.assertIn("wherein 'N' represents", patent.elements[3].text)

    def test_preserves_inline_user_supplied_colon_labels(self) -> None:
        inline_claim = " ".join(line.strip() for line in PDCCH_CLAIM.splitlines())

        patent = parse_patent(inline_claim)

        self.assertEqual(["1", "1.1", "1.2", "1.3", "1.4"], [element.element_label for element in patent.elements])
        self.assertEqual(5, len(patent.elements))

    def test_numbered_claim_without_user_element_labels_still_splits(self) -> None:
        patent = parse_patent("1. A method comprising receiving a signal; decoding the signal.")

        self.assertEqual(["1.1", "1.2", "1.3"], [element.element_label for element in patent.elements])


if __name__ == "__main__":
    unittest.main()
