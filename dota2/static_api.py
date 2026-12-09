from __future__ import annotations

import argparse
import json
from pathlib import Path

from .api import API_VERSION, OPENAPI, build_response


ENDPOINTS = {
    "health": "/api/v1/health",
    "freshness": "/api/v1/freshness",
    "snapshot": "/api/v1/snapshot",
    "teams": "/api/v1/teams",
    "players": "/api/v1/players",
    "rosters": "/api/v1/rosters",
    "series": "/api/v1/series",
    "matches": "/api/v1/matches",
    "decisions": "/api/v1/decisions",
    "quality": "/api/v1/quality",
}


def publish_static_api(snapshot: dict, output_dir: str | Path) -> dict:
    """Materialize the versioned read-only JSON API from one canonical snapshot.

    No web process, paid host, API key, or external runtime is required.
    Freshness responses carry source timestamps and are evaluated by clients
    against their current clock; generated_at_utc documents materialization time.
    """
    if not isinstance(snapshot, dict) or not snapshot.get("snapshot_id"):
        raise ValueError("A canonical snapshot with snapshot_id is required")

    target = Path(output_dir)
    target.mkdir(parents=True, exist_ok=True)
    written = []
    for name, route in ENDPOINTS.items():
        status, payload = build_response(route, snapshot, static=True)
        if status != 200:
            raise RuntimeError(f"Static API endpoint {route} failed: HTTP {status}")
        payload = dict(payload)
        payload["api_version"] = API_VERSION
        payload["generated_at_utc"] = snapshot.get("captured_at_utc")
        path = target / f"{name}.json"
        path.write_text(
            json.dumps(payload, ensure_ascii=False, separators=(",", ":")) + "\n",
            encoding="utf-8",
        )
        written.append(path.name)

    openapi = dict(OPENAPI)
    openapi["servers"] = [{"url": "./"}]
    openapi["paths"] = {
        f"/{name}.json": {"get": {"summary": f"Static API endpoint: {name}"}}
        for name in ENDPOINTS
    }
    openapi["paths"]["/openapi.json"] = {"get": {"summary": "OpenAPI description"}}
    (target / "openapi.json").write_text(
        json.dumps(openapi, ensure_ascii=False, separators=(",", ":")) + "\n",
        encoding="utf-8",
    )
    written.append("openapi.json")
    return {
        "status": "PUBLISHED",
        "snapshot_id": snapshot["snapshot_id"],
        "endpoint_count": len(written),
        "files": written,
        "mode": "static-read-only-json",
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Build Dota2ty static JSON API")
    parser.add_argument("--snapshot", default="dota2/output/latest.json")
    parser.add_argument("--output", default="bridge/api/v1")
    args = parser.parse_args()
    snapshot = json.loads(Path(args.snapshot).read_text(encoding="utf-8"))
    result = publish_static_api(snapshot, args.output)
    print("DOTA2TY STATIC API:", json.dumps(result, ensure_ascii=False))
    if result.get("status") != "PUBLISHED":
        raise RuntimeError("Static API publication failed")


if __name__ == "__main__":
    main()
