from __future__ import annotations

import json
import os
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

from .checkpoints import GAME_CHECKPOINT_MINUTES
from .fixtures import upcoming_fixtures
from .identity import canonical_team
from .live import tracked_live_games
from .reconcile import build_fixture_map_candidates, build_live_map_links, build_map_records
from .store import Store
from .providers.opendota import fetch_pro_matches, fetch_live


TARGETS = {"Team Yandex", "Team Liquid"}


def _team_history(matches):
    result = []
    seen = set()
    for match in matches:
        match_id = match.get("match_id")
        if match_id is None or str(match_id) in seen:
            continue
        seen.add(str(match_id))
        radiant = match.get("radiant_name") or match.get("radiant_team")
        dire = match.get("dire_name") or match.get("dire_team")
        if not any(canonical_team(x) for x in (radiant, dire)):
            continue
        result.append(match)
    return result


def _grade_counts(rows):
    return dict(Counter(x.get("quality_grade", "C") for x in rows))


class SnapshotCollector:
    def __init__(self):
        self.output_dir = Path(os.getenv("OUTPUT_DIR", "dota2/output"))
        self.output_dir.mkdir(parents=True, exist_ok=True)
        self.stale_after = int(os.getenv("SOURCE_STALE_SECONDS", "60"))
        self.store = Store()

    def build(self):
        captured = datetime.now(timezone.utc).isoformat()
        pro = fetch_pro_matches()
        live_source = fetch_live()

        history = _team_history(pro.get("matches", []))
        maps = build_map_records(history)
        live_games = tracked_live_games(live_source, captured, self.stale_after)
        fixtures = upcoming_fixtures(hours=72)
        live_links = build_live_map_links(live_games, maps)
        fixture_candidates = build_fixture_map_candidates(fixtures, maps)

        snapshot = {
            "schema_version": 2,
            "snapshot_id": str(uuid4()),
            "report_type": "DOTA2_TEAM_INTELLIGENCE_SNAPSHOT",
            "captured_at_utc": captured,
            "timezone": "UTC",
            "target_teams": ["Team Yandex", "Team Liquid"],
            "bookmaker_data_used": False,
            "source_policy": {
                "bookmaker_sources_allowed": False,
                "sources": ["OpenDotaProMatches", "OpenDotaLive"],
                "future_schedule_policy": "Only user-supplied fixtures with a source URL are treated as scheduled.",
            },
            "source_health": {
                "OpenDotaProMatches": {
                    "status": pro.get("status"),
                    "meta": pro.get("meta"),
                    "records_received": len(pro.get("matches", [])),
                },
                "OpenDotaLive": {
                    "status": live_source.get("status"),
                    "meta": live_source.get("meta"),
                    "records_received": len(live_source.get("matches", [])),
                },
            },
            "series_fixtures": fixtures,
            "map_records": maps,
            "live_games": live_games,
            "live_map_links": live_links,
            "fixture_map_candidates": fixture_candidates,
            "checkpoint_policy_minutes": list(GAME_CHECKPOINT_MINUTES),
            "forecast": {
                "model_status": "NOT_CALIBRATED",
                "numeric_probabilities_emitted": False,
                "series_forecast": "NOT_AVAILABLE",
                "map_forecast": "NOT_AVAILABLE",
                "reason": "A temporally validated and calibrated prediction model has not yet been established.",
            },
            "decision": {
                "series": "NO_PICK",
                "current_map": "NO_PICK",
                "reason": [
                    "No calibrated probability model.",
                    f"Live source must be FRESH and not older than {self.stale_after} seconds.",
                    "Bookmaker data is intentionally excluded.",
                ],
            },
            "data_quality": {
                "tracked_history_maps": len(maps),
                "live_games": len(live_games),
                "live_fresh": sum(x.get("freshness") == "FRESH" for x in live_games),
                "live_stale": sum(x.get("freshness") == "STALE" for x in live_games),
                "live_unknown_freshness": sum(x.get("freshness") == "UNKNOWN" for x in live_games),
                "map_grade_counts": _grade_counts(maps),
                "live_link_grade_counts": _grade_counts(live_links),
                "series_fixture_links_are_candidates_only": True,
            },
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
    print("Map records:", len(snapshot["map_records"]))
    print("Live games:", len(snapshot["live_games"]))
    print("Fixtures:", len(snapshot["series_fixtures"]))
    print("Decision:", snapshot["decision"])
