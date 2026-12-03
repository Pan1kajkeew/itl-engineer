from __future__ import annotations
import json
import os
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

from .providers.pandascore import fetch_matches as fetch_pandascore
from .providers.opendota import fetch_pro_matches, fetch_live
from .reconcile import build_series_records, build_map_records, build_series_map_candidates
from .live import tracked_live_games
from .store import Store

class SnapshotCollector:
    def __init__(self):
        self.output_dir = Path(os.getenv("OUTPUT_DIR", "dota2/output"))
        self.output_dir.mkdir(parents=True, exist_ok=True)
        self.stale_after = int(os.getenv("SOURCE_STALE_SECONDS", "60"))
        self.store = Store()

    @staticmethod
    def _counts(records):
        counts = {}
        for record in records:
            grade = record.get("quality_grade", "C")
            counts[grade] = counts.get(grade, 0) + 1
        return counts

    def build(self):
        panda = fetch_pandascore()
        pro = fetch_pro_matches()
        live = fetch_live()
        captured = datetime.now(timezone.utc).isoformat()

        series = build_series_records(panda.get("matches", []))
        maps = build_map_records(pro.get("matches", []))
        live_games = tracked_live_games(live, captured, self.stale_after)
        candidates = build_series_map_candidates(series, maps)

        snapshot = {
            "schema_version": 2,
            "snapshot_id": str(uuid4()),
            "captured_at_utc": captured,
            "timezone": "UTC",
            "target_teams": ["Team Yandex", "Team Liquid"],
            "bookmaker_data_used": False,
            "source_policy": {
                "bookmaker_sources_allowed": False,
                "pandascore_scope": "free fixtures, schedule and series results only",
                "pandascore_per_game_stats": False,
                "pandascore_live_frames": False,
                "opendota_live_feed": True
            },
            "source_health": {
                "PandaScore": {"status": panda.get("status"), "endpoints": panda.get("endpoints", {}),
                               "records_received": len(panda.get("matches", []))},
                "OpenDotaProMatches": {"status": pro.get("status"),
                                       "fetched_at_utc": (pro.get("meta") or {}).get("fetched_at_utc"),
                                       "records_received": len(pro.get("matches", []))},
                "OpenDotaLive": {"status": live.get("status"),
                                 "fetched_at_utc": (live.get("meta") or {}).get("fetched_at_utc"),
                                 "records_received": len(live.get("matches", []))}
            },
            "series": series,
            "maps": maps,
            "live_games": live_games,
            "series_map_candidates": candidates,
            "forecast": {
                "model_status": "NOT_CALIBRATED",
                "series_forecast": "NOT_AVAILABLE",
                "map_forecast": "NOT_AVAILABLE",
                "reason": "No temporally validated and calibrated prediction model is installed."
            },
            "decision": {
                "series": "NO_PICK",
                "current_map": "NO_PICK",
                "reason": [
                    "Prediction model is not calibrated.",
                    f"Live decision requires source data age <= {self.stale_after} seconds.",
                    "Bookmaker odds, lines and expected value are intentionally not collected."
                ]
            },
            "data_quality": {
                "series_grade_counts": self._counts(series),
                "map_grade_counts": self._counts(maps),
                "map_links_are_candidates_only": True,
                "missing_live_timestamps": sum(x.get("data_age_seconds") is None for x in live_games),
                "stale_live_games": sum(x.get("freshness") == "STALE" for x in live_games)
            }
        }

        stamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
        path = self.output_dir / f"snapshot_{stamp}.json"
        text = json.dumps(snapshot, ensure_ascii=False, indent=2)
        path.write_text(text, encoding="utf-8")
        (self.output_dir / "latest.json").write_text(text, encoding="utf-8")
        self.store.save_snapshot(snapshot, str(path))
        return snapshot, path

if __name__ == "__main__":
    snapshot, path = SnapshotCollector().build()
    print("Snapshot:", path)
    print("Series:", len(snapshot["series"]))
    print("Maps:", len(snapshot["maps"]))
    print("Live target games:", len(snapshot["live_games"]))
    print("Decision:", snapshot["decision"])
