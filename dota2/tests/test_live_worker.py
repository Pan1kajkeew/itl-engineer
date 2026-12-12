from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path

from dota2.live_worker import _safe_filename_token, _write_checkpoint


class LiveWorkerPathTests(unittest.TestCase):
    def test_external_id_is_reduced_to_a_single_safe_filename_component(self):
        token = _safe_filename_token("../../../../var/log/dota2\\checkpoint")
        self.assertNotIn("/", token)
        self.assertNotIn("\\\\", token)
        self.assertNotIn("..", token)
        self.assertRegex(token, r"^[A-Za-z0-9_-]+$")

    def test_live_checkpoint_cannot_escape_live_output_directory(self):
        with tempfile.TemporaryDirectory() as temporary:
            previous = os.environ.get("OUTPUT_DIR")
            os.environ["OUTPUT_DIR"] = temporary
            try:
                output_dir = Path(temporary) / "live"
                path, payload = _write_checkpoint(
                    {
                        "match_id": "../../../../escaped/outside",
                        "source_updated_at": None,
                        "data_age_seconds": None,
                        "source_delay_seconds": None,
                        "freshness": "UNKNOWN",
                        "map_id": "../../../../escaped/outside",
                        "map_number": None,
                        "radiant_team": "Team Yandex",
                        "dire_team": "Team Liquid",
                        "tracked_teams": ["Team Yandex"],
                        "game_time_seconds": 900,
                        "game_minute": 15,
                        "signal_eligible": False,
                    },
                    checkpoint=15,
                    lag=0,
                    source_meta={},
                )
                self.assertEqual(path.parent.resolve(), output_dir.resolve())
                self.assertTrue(path.is_file())
                self.assertEqual(payload["match_id"], "../../../../escaped/outside")
            finally:
                if previous is None:
                    os.environ.pop("OUTPUT_DIR", None)
                else:
                    os.environ["OUTPUT_DIR"] = previous


if __name__ == "__main__":
    unittest.main()
