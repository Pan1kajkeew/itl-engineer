from __future__ import annotations

import json
import os
import threading
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse

from .quality import parse_time

API_VERSION = "1.0.0"
DEFAULT_SNAPSHOT_URL = (
    "https://raw.githubusercontent.com/Pan1kajkeew/itl-engineer/"
    "chatgpt-bridge-inbox/bridge/latest.json"
)
DASHBOARD_HTML = r"""<!doctype html>
<html lang="ru">
<head>
<meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Dota2ty · Intelligence</title>
<style>
:root{color-scheme:dark;--bg:#0b1020;--panel:#151d31;--line:#26334e;--muted:#9aa8bf;--text:#edf3ff;--green:#32c48d;--yellow:#f0bb55;--red:#f07878}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--text);font:15px/1.5 system-ui,-apple-system,Segoe UI,sans-serif}
main{max-width:1180px;margin:auto;padding:24px 18px 48px}header{display:flex;justify-content:space-between;align-items:center;gap:12px;flex-wrap:wrap;margin-bottom:22px}
h1{font-size:25px;margin:0}h2{font-size:17px;margin:0 0 14px}.muted{color:var(--muted)}.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(210px,1fr));gap:12px;margin:14px 0}
.card{background:var(--panel);border:1px solid var(--line);border-radius:14px;padding:16px;min-width:0}.value{font-size:23px;font-weight:700;margin-top:5px;overflow-wrap:anywhere}
.status{font-weight:700}.FRESH,.OK{color:var(--green)}.STALE,.DEGRADED{color:var(--yellow)}.UNKNOWN,.ERROR{color:var(--red)}
section{margin-top:18px}.tablewrap{overflow:auto}table{border-collapse:collapse;width:100%;min-width:540px}td,th{text-align:left;padding:10px;border-bottom:1px solid var(--line)}th{color:var(--muted);font-weight:600}
.pill{display:inline-block;border:1px solid var(--line);border-radius:20px;padding:3px 9px;font-size:12px}.reason{white-space:normal;overflow-wrap:anywhere}
button{background:#263a5b;color:var(--text);border:1px solid #3b5279;border-radius:9px;padding:8px 12px;font:inherit}
@media(max-width:600px){main{padding:18px 12px 32px}h1{font-size:21px}.value{font-size:20px}}
</style></head>
<body><main>
<header><div><h1>Dota2ty Intelligence</h1><div class="muted">Единый snapshot · API v1 · независимый контроль свежести</div></div><button id="refresh">Обновить</button></header>
<div id="summary" class="grid"><div class="card">Загрузка данных…</div></div>
<section class="card"><h2>Состояние контуров</h2><div id="health" class="reason muted">Получение статусов…</div></section>
<section class="card"><h2>Ближайшие серии</h2><div class="tablewrap"><table><thead><tr><th>Время UTC</th><th>Команды</th><th>Формат</th><th>Статус</th></tr></thead><tbody id="series"><tr><td colspan="4">Загрузка…</td></tr></tbody></table></div></section>
<section class="card"><h2>Решение системы</h2><div id="decision" class="reason muted">Загрузка…</div></section>
<section class="card"><h2>Источники</h2><div id="sources" class="reason muted">Загрузка…</div></section>
<div class="muted" style="margin-top:18px">Данные: OpenDota / PandaScore. Букмекерские коэффициенты не используются. Численные вероятности отображаются только если их допускает валидированная модель.</div>
</main>
<script>
const $=id=>document.getElementById(id);
const esc=v=>String(v??"—").replace(/[&<>"']/g,c=>({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));
const cls=v=>/^(FRESH|OK|STALE|UNKNOWN|DEGRADED|ERROR)$/.test(String(v))?String(v):"UNKNOWN";
async function load(){
  $("refresh").disabled=true;
  try{
    const [f,s,d,q]=await Promise.all(["freshness","series","decisions","quality"].map(x=>fetch("/api/v1/"+x,{cache:"no-store"}).then(r=>r.json())));
    $("summary").innerHTML=[
      ["Данные","<span class='"+cls(f.data_freshness)+"'>"+esc(f.data_freshness)+"</span>"],
      ["Scheduler","<span class='"+cls(f.scheduler?.status)+"'>"+esc(f.scheduler?.status)+"</span>"],
      ["Snapshot ID",esc(f.snapshot_id)],
      ["Возраст snapshot",f.age_seconds==null?"UNKNOWN":esc(Math.floor(f.age_seconds/60)+" мин")]
    ].map(([k,v])=>"<div class='card'><div class='muted'>"+k+"</div><div class='value'>"+v+"</div></div>").join("");
    const worker=f.runtime_worker||{};
    $("health").innerHTML=[
      ["Последний snapshot",f.captured_at_utc],["Scheduler reason",f.scheduler?.reason_code],
      ["Последний cron",f.scheduler?.last_successful_run_at_utc],["Пропущенные интервалы",f.scheduler?.estimated_missed_intervals],
      ["Render worker",worker.status||"UNKNOWN"],["Worker heartbeat",worker.heartbeat_at_utc],
      ["Telegram poller owner",worker.telegram_poller_owner||"UNKNOWN"],["Persistence after restart",worker.restart_recovery||"UNKNOWN"]
    ].map(([k,v])=>"<div><span class='muted'>"+esc(k)+": </span>"+esc(v)+"</div>").join("");
    const rows=s.series||[];
    $("series").innerHTML=rows.length?rows.slice(0,20).map(x=>"<tr><td>"+esc(x.scheduled_start_utc)+"</td><td>"+esc((x.teams||[]).join(" — "))+"</td><td>"+esc(x.series_format)+"</td><td>"+esc(x.status)+"</td></tr>").join(""):"<tr><td colspan='4'>Нет подтверждённых серий</td></tr>";
    const dec=d.decision||{};
    $("decision").innerHTML="<div><b>"+esc(dec.series||"WAIT")+"</b> · "+esc(dec.recommended_team||"Нет подтверждённого кандидата")+"</div><div class='muted'>"+esc((dec.reason||[]).join("; "))+"</div><div class='muted'>Numeric probability: "+esc(dec.numeric_probability??"NOT AVAILABLE")+"</div>";
    $("sources").innerHTML=Object.entries(q.source_health||{}).map(([k,v])=>"<div><span class='muted'>"+esc(k)+": </span><span class='"+cls(v.status)+"'>"+esc(v.status)+"</span> · "+esc(v.records_received??v.returned_count??"")+"</div>").join("")||"UNKNOWN";
  }catch(e){$("health").textContent="Не удалось загрузить API: "+e}
  finally{$("refresh").disabled=false}
}
$("refresh").addEventListener("click",load);load();setInterval(load,30000);
</script></body></html>"""


class SnapshotProvider:
    def __init__(self, url: str | None = None, cache_seconds: int = 10):
        self.url = url or os.getenv("DOTA2_API_SNAPSHOT_URL", DEFAULT_SNAPSHOT_URL)
        self.cache_seconds = max(0, int(cache_seconds))
        self._lock = threading.Lock()
        self._snapshot = None
        self._loaded_at = 0.0
        self._last_error = None

    def load(self):
        with self._lock:
            now = time.monotonic()
            if self._snapshot is not None and now - self._loaded_at < self.cache_seconds:
                return self._snapshot, self._last_error
            request = urllib.request.Request(
                self.url,
                headers={"User-Agent": "Dota2ty-API/1.0", "Accept": "application/json"},
            )
            try:
                with urllib.request.urlopen(request, timeout=8) as response:
                    payload = json.loads(response.read().decode("utf-8"))
                if not isinstance(payload, dict) or not payload.get("snapshot_id"):
                    raise ValueError("Snapshot payload is missing snapshot_id")
                self._snapshot = payload
                self._loaded_at = now
                self._last_error = None
            except (OSError, ValueError, urllib.error.URLError) as exc:
                self._last_error = type(exc).__name__
                if self._snapshot is None:
                    return None, self._last_error
            return self._snapshot, self._last_error


def build_freshness(snapshot, now=None, stale_after_seconds=900):
    now = now or datetime.now(timezone.utc)
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    captured_value = (snapshot or {}).get("captured_at_utc")
    captured = parse_time(captured_value)
    age = None if captured is None else int((now.astimezone(timezone.utc) - captured).total_seconds())
    if age is None or age < -5:
        data_status = "UNKNOWN"
        age = None
    elif age > max(1, int(stale_after_seconds)):
        data_status = "STALE"
    else:
        data_status = "FRESH"
    scheduler = (snapshot or {}).get("scheduler_health")
    if not isinstance(scheduler, dict):
        scheduler = ((snapshot or {}).get("source_health") or {}).get("GitHubActionsScheduler")
    if not isinstance(scheduler, dict):
        scheduler = {"status": "UNKNOWN", "reason_code": "SCHEDULER_STATUS_MISSING"}
    runtime = (snapshot or {}).get("runtime_health")
    if not isinstance(runtime, dict):
        runtime = {"status": "UNKNOWN", "reason_code": "RENDER_RUNTIME_NOT_REPORTED"}
    return {
        "api_version": API_VERSION,
        "snapshot_id": (snapshot or {}).get("snapshot_id"),
        "captured_at_utc": captured_value,
        "age_seconds": max(0, age) if age is not None else None,
        "stale_after_seconds": max(1, int(stale_after_seconds)),
        "data_freshness": data_status,
        "scheduler": scheduler,
        "runtime_worker": runtime,
    }


def build_response(path, snapshot, *, now=None, stale_after_seconds=900, load_error=None):
    if path == "/health":
        return 200, {"status": "OK", "api_version": API_VERSION}
    if snapshot is None:
        return 503, {
            "api_version": API_VERSION,
            "status": "UNKNOWN",
            "reason_code": "SNAPSHOT_UNAVAILABLE",
            "source_error": load_error,
        }
    freshness = build_freshness(snapshot, now, stale_after_seconds)
    if path in {"/api/v1/health", "/api/v1"}:
        return 200, {
            "api_version": API_VERSION,
            "status": "OK" if freshness["data_freshness"] == "FRESH" else "DEGRADED",
            "snapshot_id": snapshot.get("snapshot_id"),
            "data_freshness": freshness["data_freshness"],
            "scheduler_status": (freshness.get("scheduler") or {}).get("status", "UNKNOWN"),
        }
    if path == "/api/v1/freshness":
        return 200, freshness
    if path == "/api/v1/snapshot":
        return 200, snapshot
    if path == "/api/v1/teams":
        return 200, {
            "api_version": API_VERSION,
            "snapshot_id": snapshot.get("snapshot_id"),
            "target_teams": snapshot.get("target_teams") or [],
            "top_150_teams": snapshot.get("top_150_teams") or [],
            "historical_top10_teams": snapshot.get("historical_top10_teams") or [],
            "owner_top10_team_coverage": snapshot.get("owner_top10_team_coverage") or {},
        }
    if path == "/api/v1/series":
        return 200, {
            "api_version": API_VERSION,
            "snapshot_id": snapshot.get("snapshot_id"),
            "series": snapshot.get("series_fixtures") or [],
        }
    if path == "/api/v1/matches":
        return 200, {
            "api_version": API_VERSION,
            "snapshot_id": snapshot.get("snapshot_id"),
            "live_games": snapshot.get("live_games") or [],
            "map_records": snapshot.get("map_records") or [],
            "post_match_details": snapshot.get("post_match_details") or [],
        }
    if path == "/api/v1/decisions":
        return 200, {
            "api_version": API_VERSION,
            "snapshot_id": snapshot.get("snapshot_id"),
            "decision": snapshot.get("decision") or {"series": "WAIT", "current_map": "WAIT"},
            "fixture_analysis": (snapshot.get("team_analysis") or {}).get("fixture_lean") or [],
            "map_probability_forecasts": snapshot.get("map_probability_forecasts") or [],
            "forecast": snapshot.get("forecast") or {},
            "model_status": (snapshot.get("team_analysis") or {}).get("model_status") or {},
            "bookmaker_data_used": snapshot.get("bookmaker_data_used", False),
        }
    if path == "/api/v1/quality":
        return 200, {
            "api_version": API_VERSION,
            "snapshot_id": snapshot.get("snapshot_id"),
            "data_freshness": freshness["data_freshness"],
            "source_health": snapshot.get("source_health") or {},
            "data_quality": snapshot.get("data_quality") or {},
            "scheduler_health": freshness["scheduler"],
            "runtime_health": freshness["runtime_worker"],
            "calibration": snapshot.get("calibration") or {},
            "series_calibration_model": snapshot.get("series_calibration_model") or {},
            "calibration_model": snapshot.get("calibration_model") or {},
        }
    return 404, {"api_version": API_VERSION, "status": "NOT_FOUND", "path": path}


OPENAPI = {
    "openapi": "3.1.0",
    "info": {"title": "Dota2ty Intelligence API", "version": API_VERSION},
    "paths": {
        "/health": {"get": {"summary": "Process health"}},
        "/api/v1/health": {"get": {"summary": "API and snapshot health"}},
        "/api/v1/freshness": {"get": {"summary": "Unified data, scheduler and worker freshness"}},
        "/api/v1/snapshot": {"get": {"summary": "Canonical evidence snapshot"}},
        "/api/v1/teams": {"get": {"summary": "Tracked and provider teams"}},
        "/api/v1/series": {"get": {"summary": "Series fixtures"}},
        "/api/v1/matches": {"get": {"summary": "Live and completed maps"}},
        "/api/v1/decisions": {"get": {"summary": "Decision engine output and model status"}},
        "/api/v1/quality": {"get": {"summary": "Source, calibration and quality diagnostics"}},
    },
}


def load_api_response(path, provider, *, now=None, stale_after_seconds=900):
    """Keep process health independent from the remote canonical snapshot."""
    if path == "/health":
        return build_response(path, None, now=now, stale_after_seconds=stale_after_seconds)
    snapshot, error = provider.load()
    return build_response(
        path, snapshot, now=now,
        stale_after_seconds=stale_after_seconds, load_error=error,
    )


class Dota2tyHandler(BaseHTTPRequestHandler):
    provider = SnapshotProvider()

    def _send(self, status, payload, content_type="application/json; charset=utf-8"):
        body = payload.encode("utf-8") if isinstance(payload, str) else json.dumps(
            payload, ensure_ascii=False, separators=(",", ":")
        ).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Access-Control-Allow-Origin", "*")
        self.end_headers()
        self.wfile.write(body)

    def do_OPTIONS(self):
        self.send_response(204)
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")
        self.end_headers()

    def do_GET(self):
        path = urlparse(self.path).path.rstrip("/") or "/"
        if path == "/dashboard":
            return self._send(200, DASHBOARD_HTML, "text/html; charset=utf-8")
        if path == "/openapi.json":
            return self._send(200, OPENAPI)
        status, payload = load_api_response(
            path, self.provider,
            stale_after_seconds=int(os.getenv("DOTA2_API_STALE_SECONDS", "900")),
        )
        self._send(status, payload)

    def log_message(self, fmt, *args):
        print("DOTA2 API:", fmt % args)


def main():
    port = int(os.getenv("PORT", "10000"))
    server = ThreadingHTTPServer(("0.0.0.0", port), Dota2tyHandler)
    print(f"Dota2ty API v{API_VERSION} listening on 0.0.0.0:{port}")
    server.serve_forever()


if __name__ == "__main__":
    main()
