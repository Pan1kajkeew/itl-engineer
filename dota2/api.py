from __future__ import annotations

import hmac
import ipaddress
import json
import os
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlsplit

from .quality import freshness_status
from .scheduler_remote import fetch_authoritative_scheduler_health
from .store import Store

API_VERSION = "v1"
API_SCHEMA_VERSION = 1
MAX_PAGE_SIZE = 200
DEFAULT_SNAPSHOT_STALE_SECONDS = 600


def _utc_now():
    return datetime.now(timezone.utc).isoformat()


def _scheduler_health_at_request(snapshot_scheduler, now):
    """Use the same authoritative GitHub Actions source as Telegram /status."""
    result = fetch_authoritative_scheduler_health(now=now)
    source = snapshot_scheduler if isinstance(snapshot_scheduler, dict) else {}
    result["snapshot_recorded_status"] = source.get("status", "UNKNOWN")
    return result


def _is_loopback_host(host):
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def _query_one(query, key, default=None):
    values = query.get(key) if isinstance(query, dict) else None
    if not values:
        return default
    return values[0]


def _page(query, rows):
    raw_limit = _query_one(query, "limit", "50")
    raw_offset = _query_one(query, "offset", "0")
    try:
        limit = int(raw_limit)
        offset = int(raw_offset)
    except (TypeError, ValueError):
        raise ValueError("limit and offset must be integers")
    if limit < 1 or limit > MAX_PAGE_SIZE:
        raise ValueError(f"limit must be between 1 and {MAX_PAGE_SIZE}")
    if offset < 0:
        raise ValueError("offset must be non-negative")
    total = len(rows)
    return rows[offset:offset + limit], {
        "limit": limit,
        "offset": offset,
        "returned": len(rows[offset:offset + limit]),
        "total": total,
    }


def _team_matches(row, team_query):
    if not team_query:
        return True
    needle = str(team_query).casefold()
    fields = [row.get("teams"), row.get("tracked_teams")]
    text = " ".join(
        str(value)
        for group in fields
        if isinstance(group, list)
        for value in group
    )
    if not text:
        text = str(row.get("name") or row.get("team_name") or "")
    return needle in text.casefold()


def _extract_players(snapshot):
    players = {}
    for detail in snapshot.get("post_match_details") or []:
        if not isinstance(detail, dict) or detail.get("status") != "OK":
            continue
        match = detail.get("match") or {}
        match_id = match.get("match_id")
        if match_id is None:
            continue
        detail_meta = detail.get("meta") if isinstance(detail.get("meta"), dict) else {}
        detail_fetched_at = (
            detail_meta.get("fetched_at_utc")
            or detail_meta.get("collected_at_utc")
        )
        for player in match.get("players") or []:
            if not isinstance(player, dict):
                continue
            account_id = player.get("account_id")
            try:
                stable_id = int(account_id) if account_id is not None else None
            except (TypeError, ValueError):
                stable_id = None
            if stable_id == 0:
                stable_id = None
            if stable_id is not None:
                key = f"account:{stable_id}"
            else:
                key = (
                    f"match:{match_id}:slot:{player.get('player_slot')}:"
                    f"name:{player.get('personaname') or player.get('name') or 'UNKNOWN'}"
                )
            row = {
                "player_id": str(stable_id) if stable_id is not None else None,
                "identity_status": (
                    "ACCOUNT_ID_CONFIRMED" if stable_id is not None else "MATCH_LOCAL_ONLY"
                ),
                "display_name": player.get("personaname") or player.get("name"),
                "account_id": stable_id,
                "hero_id": player.get("hero_id"),
                "player_slot": player.get("player_slot"),
                "lane_role": player.get("lane_role"),
                "is_roaming": player.get("is_roaming"),
                "gpm": player.get("gold_per_min"),
                "xpm": player.get("xp_per_min"),
                "kills": player.get("kills"),
                "deaths": player.get("deaths"),
                "assists": player.get("assists"),
                "match_id": str(match_id),
                "source": "OpenDotaMatchDetails",
                "observed_at_utc": detail_fetched_at or snapshot.get("captured_at_utc"),
                "detail_fetched_at_utc": detail_fetched_at,
                "snapshot_captured_at_utc": snapshot.get("captured_at_utc"),
            }
            players.setdefault(key, row)
    return sorted(
        players.values(),
        key=lambda row: (
            row.get("display_name") or "",
            row.get("player_id") or "",
        ),
    )


def _extract_rosters(snapshot):
    rows = snapshot.get("roster_records")
    if isinstance(rows, list) and rows:
        return rows, "PRESENT_IN_SNAPSHOT"
    rows = snapshot.get("rosters")
    if isinstance(rows, list) and rows:
        return rows, "PRESENT_IN_SNAPSHOT"
    return [], "NOT_AVAILABLE_IN_CURRENT_SNAPSHOT"


class Dota2ApiService:
    """Read-only, versioned HTTP representation of the existing Dota2ty snapshot."""

    def __init__(self, store=None, token=None, allowed_origins=None):
        self.store = store or Store()
        self.token = token if token is not None else os.getenv("DOTA2_API_TOKEN", "").strip()
        configured_origins = (
            allowed_origins
            if allowed_origins is not None
            else os.getenv("DOTA2_API_CORS_ORIGINS", "")
        )
        self.allowed_origins = {
            value.strip()
            for value in (
                configured_origins.split(",")
                if isinstance(configured_origins, str)
                else configured_origins
            )
            if str(value).strip()
        }

    def authorized(self, authorization):
        if not self.token:
            return True
        prefix, _, supplied = str(authorization or "").partition(" ")
        return (
            prefix.lower() == "bearer"
            and bool(supplied)
            and hmac.compare_digest(supplied.strip(), self.token)
        )

    def load_snapshot(self):
        try:
            latest = self.store.latest_snapshot()
        except Exception:
            latest = None
        if latest:
            try:
                payload = latest[1]
                parsed = json.loads(payload) if isinstance(payload, str) else payload
                if isinstance(parsed, dict):
                    return parsed
            except (TypeError, ValueError, IndexError):
                pass

        latest_path = Path(os.getenv("OUTPUT_DIR", "dota2/output")) / "latest.json"
        try:
            parsed = json.loads(latest_path.read_text(encoding="utf-8"))
            return parsed if isinstance(parsed, dict) else None
        except (OSError, ValueError, TypeError):
            return None

    def _meta(self, snapshot=None, **extra):
        snapshot = snapshot or {}
        meta = {
            "api_version": API_VERSION,
            "schema_version": API_SCHEMA_VERSION,
            "snapshot_schema_version": snapshot.get("schema_version"),
            "snapshot_id": snapshot.get("snapshot_id"),
            "captured_at_utc": snapshot.get("captured_at_utc"),
            "generated_at_utc": _utc_now(),
        }
        meta.update(extra)
        return meta

    def _envelope(self, data, snapshot=None, **meta):
        return {
            "api_version": API_VERSION,
            "schema_version": API_SCHEMA_VERSION,
            "data": data,
            "meta": self._meta(snapshot, **meta),
        }

    def _openapi(self):
        paths = {
            "/healthz": "Process liveness",
            "/readyz": "Readiness and latest snapshot availability",
            "/v1/snapshot": "Complete latest Dota2ty evidence snapshot",
            "/v1/freshness": "Snapshot and provider freshness diagnostics",
            "/v1/teams": "Tracked, dynamic directory and historical Top-10 cohorts",
            "/v1/players": "Observed player records from successful match details",
            "/v1/rosters": "Roster evidence available in the current snapshot",
            "/v1/series": "PandaScore/manual series fixtures",
            "/v1/series/{series_id}": "Series fixture by provider/manual fixture ID",
            "/v1/matches": "Completed map records keyed by exact OpenDota match ID",
            "/v1/matches/{match_id}": "Completed map by exact OpenDota match ID",
            "/v1/live": "Current normalized live-game observations",
            "/v1/forecast": "Forecast model states and eligible calibrated map baselines",
            "/v1/decision": "Current categorical decisions and reason codes",
            "/v1/quality": "Data quality, source health and model diagnostics",
        }
        return {
            "openapi": "3.1.0",
            "info": {
                "title": "Dota2ty API",
                "version": API_VERSION,
                "description": (
                    "Read-only API over the canonical Dota2ty snapshot. "
                    "No bookmaker inputs are collected or exposed."
                ),
            },
            "servers": [{"url": "/"}],
            "paths": {
                path: {
                    "get": {
                        "summary": summary,
                        "responses": {
                            "200": {"description": "Successful versioned response"},
                            "401": {"description": "Bearer token required"},
                            "503": {"description": "Latest snapshot unavailable"},
                        },
                    }
                }
                for path, summary in paths.items()
            },
            "components": {
                "securitySchemes": {
                    "BearerAuth": {"type": "http", "scheme": "bearer"}
                },
                "schemas": {
                    "ApiEnvelope": {
                        "type": "object",
                        "required": ["api_version", "schema_version", "data", "meta"],
                        "properties": {
                            "api_version": {"type": "string", "const": API_VERSION},
                            "schema_version": {"type": "integer", "const": API_SCHEMA_VERSION},
                            "data": {},
                            "meta": {"type": "object"},
                        },
                    },
                    "Decision": {
                        "type": "object",
                        "description": (
                            "Existing snapshot decision object. WAIT and NOT_CALIBRATED "
                            "are valid states and must not be converted into numeric probabilities."
                        ),
                    },
                    "FreshnessStatus": {
                        "type": "string",
                        "enum": ["FRESH", "STALE", "UNKNOWN", "FUTURE_TIMESTAMP"],
                    },
                },
            },
        }

    def handle_get(self, path, query=None, authorization=None):
        try:
            return self._handle_get(path, query=query, authorization=authorization)
        except ValueError as exc:
            return 400, {"error": "INVALID_QUERY", "message": str(exc)}

    def _handle_get(self, path, query=None, authorization=None):
        query = query or {}
        if path == "/healthz":
            try:
                self.store.latest_snapshot()
                return 200, {
                    "service": "dota2ty-api",
                    "status": "ok",
                    "api_version": API_VERSION,
                }
            except Exception:
                return 503, {
                    "service": "dota2ty-api",
                    "status": "degraded",
                    "reason": "STORE_UNAVAILABLE",
                }

        if path == "/readyz":
            snapshot = self.load_snapshot()
            if snapshot is None:
                return 503, {
                    "service": "dota2ty-api",
                    "status": "not_ready",
                    "reason": "LATEST_SNAPSHOT_UNAVAILABLE",
                }
            return 200, {
                "service": "dota2ty-api",
                "status": "ready",
                "snapshot_id": snapshot.get("snapshot_id"),
                "captured_at_utc": snapshot.get("captured_at_utc"),
            }

        if path == "/openapi.json":
            if not self.authorized(authorization):
                return 401, {"error": "UNAUTHORIZED"}
            return 200, self._openapi()

        if not path.startswith("/v1/"):
            return 404, {"error": "NOT_FOUND", "path": path}

        if not self.authorized(authorization):
            return 401, {"error": "UNAUTHORIZED"}

        snapshot = self.load_snapshot()
        if snapshot is None:
            return 503, {"error": "SNAPSHOT_UNAVAILABLE", "status": "UNKNOWN"}

        if path == "/v1/snapshot":
            return 200, self._envelope(snapshot, snapshot)

        if path == "/v1/freshness":
            captured = snapshot.get("captured_at_utc")
            now = _utc_now()
            try:
                stale_after = int(os.getenv(
                    "DOTA2_SNAPSHOT_STALE_SECONDS",
                    str(DEFAULT_SNAPSHOT_STALE_SECONDS),
                ))
            except (TypeError, ValueError):
                stale_after = DEFAULT_SNAPSHOT_STALE_SECONDS
            stale_after = max(60, stale_after)
            source_health = snapshot.get("source_health") or {}
            scheduler_snapshot = (
                source_health.get("GitHubActionsScheduler")
                or snapshot.get("scheduler_health")
                or {}
            )
            scheduler_now = now
            scheduler_status = _scheduler_health_at_request(
                scheduler_snapshot,
                scheduler_now,
            )
            sources = {}
            for name, row in source_health.items():
                if not isinstance(row, dict):
                    continue
                meta = row.get("meta") if isinstance(row.get("meta"), dict) else {}
                observed_at = (
                    row.get("fetched_at_utc")
                    or row.get("checked_at_utc")
                    or row.get("last_success_at_utc")
                    or meta.get("fetched_at_utc")
                    or meta.get("updated_at_utc")
                )
                source_stale_after = 60 if name == "OpenDotaLive" else 600
                sources[name] = {
                    "provider_status": row.get("status") or "UNKNOWN",
                    "freshness": (
                        freshness_status(observed_at, now, stale_after=source_stale_after)
                        if observed_at else "UNKNOWN"
                    ),
                    "observed_at_utc": observed_at,
                    "records_received": row.get("records_received"),
                    "source": row.get("source"),
                }
            data = {
                "snapshot": {
                    "status": freshness_status(captured, now, stale_after=stale_after),
                    "captured_at_utc": captured,
                    "stale_after_seconds": stale_after,
                },
                "sources": sources,
                "scheduler": scheduler_status,
            }
            return 200, self._envelope(data, snapshot)

        if path == "/v1/teams":
            data = {
                "tracked": snapshot.get("target_teams") or snapshot.get("tracked_teams") or [],
                "directory": snapshot.get("top_150_teams") or [],
                "historical_top10": snapshot.get("historical_top10_teams") or [],
                "cohort_semantics": {
                    "tracked": "Owner/runtime tracked aliases; not equivalent to provider ranking.",
                    "directory": "Dynamic OpenDota team directory; not asserted as a world ranking.",
                    "historical_top10": "Historical calibration diagnostic cohort; not ten individual models.",
                },
            }
            return 200, self._envelope(data, snapshot)

        if path == "/v1/players":
            rows = _extract_players(snapshot)
            page, pagination = _page(query, rows)
            return 200, self._envelope(page, snapshot, pagination=pagination)

        if path == "/v1/rosters":
            rows, coverage_status = _extract_rosters(snapshot)
            page, pagination = _page(query, rows)
            return 200, self._envelope(
                {"items": page, "coverage_status": coverage_status},
                snapshot,
                pagination=pagination,
            )

        if path == "/v1/series" or path.startswith("/v1/series/"):
            rows = snapshot.get("series_fixtures") or []
            if path.startswith("/v1/series/"):
                fixture_id = unquote(path.rsplit("/", 1)[-1]).strip()
                rows = [
                    row for row in rows
                    if str(row.get("id") or row.get("fixture_id") or "") == fixture_id
                ]
                if not rows:
                    return 404, {"error": "SERIES_NOT_FOUND", "series_id": fixture_id}
                return 200, self._envelope(rows[0], snapshot)
            team_query = _query_one(query, "team")
            if team_query:
                rows = [row for row in rows if _team_matches(row, team_query)]
            page, pagination = _page(query, rows)
            return 200, self._envelope(page, snapshot, pagination=pagination)

        if path == "/v1/matches" or path.startswith("/v1/matches/"):
            rows = snapshot.get("map_records") or []
            if path.startswith("/v1/matches/"):
                match_id = unquote(path.rsplit("/", 1)[-1]).strip()
                rows = [
                    row for row in rows
                    if str(row.get("match_id") or row.get("map_id") or "") == match_id
                ]
                if not rows:
                    return 404, {"error": "MATCH_NOT_FOUND", "match_id": match_id}
                return 200, self._envelope(rows[0], snapshot)
            team_query = _query_one(query, "team")
            if team_query:
                rows = [row for row in rows if _team_matches(row, team_query)]
            page, pagination = _page(query, rows)
            return 200, self._envelope(page, snapshot, pagination=pagination)

        if path == "/v1/live":
            rows = snapshot.get("live_games") or []
            team_query = _query_one(query, "team")
            if team_query:
                rows = [row for row in rows if _team_matches(row, team_query)]
            page, pagination = _page(query, rows)
            return 200, self._envelope(page, snapshot, pagination=pagination)

        if path == "/v1/forecast":
            map_model = snapshot.get("calibration_model") or {}
            series_model = snapshot.get("series_calibration_model") or {}
            forecast = snapshot.get("forecast") or {}
            eligible_maps = [
                row for row in (snapshot.get("map_probability_forecasts") or [])
                if isinstance(row, dict)
                and row.get("status") == "CALIBRATED"
                and row.get("radiant_win_probability") is not None
                and row.get("dire_win_probability") is not None
            ]
            data = {
                "map": {
                    "status": map_model.get("status", "NOT_INITIALIZED"),
                    "scope": map_model.get("team_scope", "UNKNOWN"),
                    "numeric_probabilities_allowed": bool(
                        map_model.get("numeric_probabilities_allowed", False)
                    ),
                    "probability_type": "PREMATCH_MAP_BASELINE_ONLY",
                    "forecasts": eligible_maps if map_model.get("numeric_probabilities_allowed") is True else [],
                },
                "series": {
                    "status": series_model.get("status", "NOT_INITIALIZED"),
                    "numeric_probabilities_allowed": bool(
                        series_model.get("numeric_probabilities_allowed", False)
                    ),
                    "sample_counts": series_model.get("sample_counts", {}),
                    "blockers": series_model.get("blockers", []),
                    "numeric_probability": None,
                },
                "live": {
                    "status": forecast.get("live_probability_model_status", "NOT_CALIBRATED"),
                    "numeric_probabilities_allowed": False,
                    "numeric_probability": None,
                },
                "scope_note": (
                    "A calibrated map pre-match baseline is not a series forecast or an in-game live probability."
                ),
            }
            return 200, self._envelope(data, snapshot)

        if path == "/v1/decision":
            data = {
                "decision": snapshot.get("decision") or {"series": "WAIT", "current_map": "WAIT"},
                "forecast_status": {
                    "series": (snapshot.get("series_calibration_model") or {}).get(
                        "status", "NOT_CALIBRATED"
                    ),
                    "live": (snapshot.get("forecast") or {}).get(
                        "live_probability_model_status", "NOT_CALIBRATED"
                    ),
                    "map": (snapshot.get("calibration_model") or {}).get(
                        "status", "NOT_CALIBRATED"
                    ),
                },
                "bookmaker_data_used": False,
            }
            return 200, self._envelope(data, snapshot)

        if path == "/v1/quality":
            data = {
                "data_quality": snapshot.get("data_quality") or {},
                "source_health": snapshot.get("source_health") or {},
                "owner_top10_team_coverage": snapshot.get("owner_top10_team_coverage") or {},
                "team_universe": snapshot.get("team_universe") or {},
                "roster_coverage": (
                    snapshot.get("roster_quality")
                    or (snapshot.get("series_calibration_model") or {}).get("collection")
                    or {"status": "NOT_AVAILABLE"}
                ),
            }
            return 200, self._envelope(data, snapshot)

        return 404, {"error": "ENDPOINT_NOT_FOUND", "path": path}


class Dota2ApiHandler(BaseHTTPRequestHandler):
    server_version = "Dota2tyAPI/1.0"

    def _cors_headers(self):
        origin = self.headers.get("Origin")
        if origin and (
            origin in self.server.service.allowed_origins
            or "*" in self.server.service.allowed_origins
        ):
            self.send_header(
                "Access-Control-Allow-Origin",
                "*" if "*" in self.server.service.allowed_origins else origin,
            )
            self.send_header("Vary", "Origin")

    def do_OPTIONS(self):
        self.send_response(204)
        self._cors_headers()
        self.send_header("Access-Control-Allow-Methods", "GET, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Authorization, Content-Type")
        self.send_header("Access-Control-Max-Age", "600")
        self.send_header("Content-Length", "0")
        self.end_headers()

    def do_GET(self):
        parsed = urlsplit(self.path)
        query = parse_qs(parsed.query, keep_blank_values=False)
        try:
            status, payload = self.server.service.handle_get(
                parsed.path,
                query=query,
                authorization=self.headers.get("Authorization"),
            )
        except ValueError as exc:
            status, payload = 400, {"error": "INVALID_QUERY", "message": str(exc)}
        except Exception as exc:
            print("Dota2ty API request failed:", type(exc).__name__)
            status, payload = 500, {"error": "INTERNAL_ERROR"}
        encoded = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self._cors_headers()
        self.send_header("Content-Length", str(len(encoded)))
        self.end_headers()
        self.wfile.write(encoded)

    def _method_not_allowed(self):
        encoded = json.dumps(
            {"error": "METHOD_NOT_ALLOWED", "allowed": ["GET", "OPTIONS"]},
            separators=(",", ":"),
        ).encode("utf-8")
        self.send_response(405)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Allow", "GET, OPTIONS")
        self.send_header("Content-Length", str(len(encoded)))
        self.end_headers()
        self.wfile.write(encoded)

    def do_POST(self):
        self._method_not_allowed()

    def do_PUT(self):
        self._method_not_allowed()

    def do_PATCH(self):
        self._method_not_allowed()

    def do_DELETE(self):
        self._method_not_allowed()

    def log_message(self, format_string, *args):
        path = urlsplit(self.path).path
        print(f"Dota2ty API {self.command} {path}: {format_string % args}")


def create_server(host=None, port=None, store=None):
    bind_host = str(host or os.getenv("DOTA2_API_HOST", "127.0.0.1"))
    try:
        bind_port = int(port if port is not None else os.getenv("DOTA2_API_PORT", "8765"))
    except (TypeError, ValueError) as exc:
        raise ValueError("DOTA2_API_PORT must be an integer") from exc
    if bind_port < 1 or bind_port > 65535:
        raise ValueError("DOTA2_API_PORT must be between 1 and 65535")

    token = os.getenv("DOTA2_API_TOKEN", "").strip()
    if not _is_loopback_host(bind_host) and not token:
        raise RuntimeError(
            "DOTA2_API_TOKEN is required when DOTA2_API_HOST is not a loopback address"
        )

    server = ThreadingHTTPServer((bind_host, bind_port), Dota2ApiHandler)
    server.daemon_threads = True
    server.service = Dota2ApiService(store=store, token=token)
    return server


def main():
    server = create_server()
    print(
        f"Dota2ty API listening on {server.server_address[0]}:{server.server_address[1]} "
        f"(read-only, schema v{API_SCHEMA_VERSION})"
    )
    try:
        server.serve_forever(poll_interval=0.5)
    except KeyboardInterrupt:
        pass
    finally:
        server.shutdown()
        server.server_close()


if __name__ == "__main__":
    main()
