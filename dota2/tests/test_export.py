import json
import tempfile
import unittest
from pathlib import Path
from zipfile import ZipFile

from dota2.export import build_analysis_bundle


class BundleTests(unittest.TestCase):
    def test_bundle_contains_evidence_and_excludes_database(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            output = root / "output"
            for folder in ("live", "prematch", "prematch_maps", "maps"):
                (output / folder).mkdir(parents=True)
            (output / "latest.json").write_text(json.dumps({
                "captured_at_utc": "2026-12-03T10:00:00Z",
                "target_teams": ["Team Yandex", "Team Liquid"],
            }), encoding="utf-8")
            (output / "live" / "live.json").write_text("{}", encoding="utf-8")
            (root / "private.sqlite3").write_text("must not be bundled", encoding="utf-8")
            prompt = root / "ANALYSIS_PROMPT.md"
            prompt.write_text("Analyze attached evidence only.", encoding="utf-8")

            archive, manifest = build_analysis_bundle(output, prompt)
            self.assertTrue(archive.is_file())
            with ZipFile(archive) as zip_file:
                names = set(zip_file.namelist())
                self.assertIn("latest_snapshot.json", names)
                self.assertIn("ANALYSIS_PROMPT.md", names)
                self.assertIn("live/live.json", names)
                self.assertIn("manifest.json", names)
                self.assertFalse(any("sqlite" in name.lower() or ".env" in name.lower() for name in names))
            self.assertFalse(manifest["bookmaker_data_used"])


if __name__ == "__main__":
    unittest.main()
