from __future__ import annotations

import unittest

from dota2.ai_live import _cost, _response_text


class AILiveTests(unittest.TestCase):
    def test_cost_uses_luna_input_and_output_rates(self):
        self.assertAlmostEqual(_cost(1_000_000, 1_000_000), 0.60)

    def test_extracts_responses_api_output_text(self):
        self.assertEqual(_response_text({"output_text": "Анализ"}), "Анализ")

    def test_extracts_nested_output_text(self):
        payload = {"output": [{"content": [{"type": "output_text", "text": "WATCH"}]}]}
        self.assertEqual(_response_text(payload), "WATCH")


if __name__ == "__main__":
    unittest.main()
