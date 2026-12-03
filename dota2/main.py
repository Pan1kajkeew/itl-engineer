import json
from datetime import datetime, timezone
from pathlib import Path

from .sources.pandascore import fetch_matches as fetch_pandascore
from .sources.opendota import fetch_matches as fetch_opendota
from .reconcile import reconcile


def main():
    captured = datetime.now(timezone.utc).isoformat()
    panda = fetch_pandascore()
    open_data = fetch_opendota()
    records = reconcile(panda.get("matches", []), open_data.get("matches", []))
    snapshot = {
        "captured_at_utc": captured,
        "sources": {
            "PandaScore": panda.get("status"),
            "OpenDota": open_data.get("status"),
        },
        "bookmaker_data_used": False,
        "tracked_teams": ["Team Yandex", "Team Liquid"],
        "matches": records,
        "decision": "NO_PICK",
        "decision_reason": "No calibrated predictive model is enabled.",
    }
    output = Path("dota2/output")
    output.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
    path = output / f"snapshot_{stamp}.json"
    path.write_text(json.dumps(snapshot, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"Snapshot saved: {path}")
    print(f"Matches: {len(records)}; decision: NO_PICK; bookmaker data: disabled")


if __name__ == "__main__":
    main()
