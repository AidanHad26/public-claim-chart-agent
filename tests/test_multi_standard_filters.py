from __future__ import annotations

import unittest
from email.message import Message
from unittest.mock import patch

from claim_chart_agent.app import _parse_generate_request, _selected_standard_values
from claim_chart_agent.vector_store import _standard_filter_terms


class MultiStandardFilterTest(unittest.TestCase):
    def test_parse_generate_request_accepts_multiple_standards(self) -> None:
        boundary = "----codextest"
        body = (
            f"--{boundary}\r\nContent-Disposition: form-data; name=\"standard\"\r\n\r\n36.211\r\n"
            f"--{boundary}\r\nContent-Disposition: form-data; name=\"standard\"\r\n\r\n36.331\r\n"
            f"--{boundary}\r\nContent-Disposition: form-data; name=\"async\"\r\n\r\n1\r\n"
            f"--{boundary}\r\nContent-Disposition: form-data; name=\"patent_text\"\r\n\r\n1. A method comprising receiving a signal.\r\n"
            f"--{boundary}--\r\n"
        ).encode()
        headers = Message()
        headers["Content-Type"] = f"multipart/form-data; boundary={boundary}"

        text, patent_context_text, standard, async_requested = _parse_generate_request(headers, body)

        self.assertIn("receiving a signal", text)
        self.assertEqual("", patent_context_text)
        self.assertEqual(standard, "36.211, 36.331")
        self.assertTrue(async_requested)

    def test_uploaded_pdf_is_context_not_claim_text(self) -> None:
        boundary = "----codextest"
        body = (
            f"--{boundary}\r\nContent-Disposition: form-data; name=\"patent_text\"\r\n\r\n1.1: receiving a signal\r\n"
            f"--{boundary}\r\nContent-Disposition: form-data; name=\"patent_pdf\"; filename=\"patent.pdf\"\r\n"
            f"Content-Type: application/pdf\r\n\r\nfake-pdf-bytes\r\n"
            f"--{boundary}--\r\n"
        ).encode()
        headers = Message()
        headers["Content-Type"] = f"multipart/form-data; boundary={boundary}"

        with patch("claim_chart_agent.app._extract_uploaded_pdf_text", return_value="Full patent context"):
            text, patent_context_text, standard, async_requested = _parse_generate_request(headers, body)

        self.assertEqual("1.1: receiving a signal", text)
        self.assertEqual("Full patent context", patent_context_text)
        self.assertEqual("", standard)
        self.assertFalse(async_requested)

    def test_selected_standard_values_round_trip(self) -> None:
        self.assertEqual(_selected_standard_values("36.211, 38.213"), ("36.211", "38.213"))

    def test_vector_store_splits_multi_standard_filter(self) -> None:
        self.assertEqual(_standard_filter_terms("36.211, 38.213"), ("36.211", "38.213"))


if __name__ == "__main__":
    unittest.main()
