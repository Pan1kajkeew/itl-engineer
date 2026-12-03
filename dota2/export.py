from __future__ import annotations

import json
import os
from datetime import datetime, timezone, timedelta
from pathlib import Path

from .identity import tracked_team_names
from zipfile import ZIP_DEFLATED, ZipFile


def build_analysis_bundle(output_dir=None, prompt_path=None, max_files_per_group=10):
    output = Path(output_dir or os.getenv("OUTPUT_DIR", "dota2/output"))
    prompt = Path(prompt_path or "dota2/ANALYSIS_PROMPT.md")
    latest = output / "latest.json"
    if not latest.is_file():
        raise FileNotFoundError("No latest snapshot. Run /snapshot first.")

    stamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
    bundle_dir = output / "bundles"
    bundle_dir.mkdir(parents=True, exist_ok=True)
    archive_path = bundle_dir / f"dota2_analysis_bundle_{stamp}.zip"

    included = []
    cutoff = datetime.now(timezone.utc) - timedelta(hours=48)
    groups = ("live", "prematch", "prematch_maps", "maps")

    with ZipFile(archive_path, "w", compression=ZIP_DEFLATED) as archive:
        archive.write(latest, "latest_snapshot.json")
        included.append("latest_snapshot.json")
        if prompt.is_file():
            archive.write(prompt, "ANALYSIS_PROMPT.md")
            included.append("ANALYSIS_PROMPT.md")

        for group in groups:
            folder = output / group
            if not folder.is_dir():
                continue
            candidates = []
            for path in folder.glob("*.json"):
                try:
                    modified = datetime.fromtimestamp(path.stat().st_mtime, timezone.utc)
                except OSError:
                    continue
                if modified >= cutoff:
                    candidates.append((modified, path))
            candidates.sort(reverse=True)
            for _, path in candidates[:max_files_per_group]:
                archive_name = f"{group}/{path.name}"
                archive.write(path, archive_name)
                included.append(archive_name)

        snapshot = json.loads(latest.read_text(encoding="utf-8"))
        manifest = {
            "report_type": "DOTA2_CHATGPT_ANALYSIS_BUNDLE",
            "created_at_utc": datetime.now(timezone.utc).isoformat(),
            "snapshot_captured_at_utc": snapshot.get("captured_at_utc"),
            "target_teams": tracked_team_names(),
            "bookmaker_data_used": False,
            "included_files": included,
            "excluded": [".env/API tokens", "SQLite runtime database", "unrelated repository files"],
            "analysis_note": "Series fixtures and individual map records are separate entities. Do not invent missing map numbers or timestamps.",
        }
        archive.writestr("manifest.json", json.dumps(manifest, ensure_ascii=False, indent=2))
    return archive_path, manifest
