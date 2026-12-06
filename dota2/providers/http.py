from __future__ import annotations

import json
import urllib.error
import urllib.request
from datetime import datetime, timezone


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def get_json(url: str, headers: dict | None = None, timeout: int = 20) -> tuple[object | None, dict]:
    request = urllib.request.Request(
        url,
        headers={
            "Accept": "application/json",
            "User-Agent": "ITL-Dota2-Intelligence/1.0",
            **(headers or {}),
        },
    )
    fetched_at = utc_now()
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            payload = json.loads(response.read().decode("utf-8"))
            meta = {
                "status": "OK",
                "http_status": response.status,
                "fetched_at_utc": fetched_at,
                "rate_limit_remaining": response.headers.get("X-Rate-Limit-Remaining"),
            }
            return payload, meta
    except urllib.error.HTTPError as exc:
        # Never include request headers or credentials in persisted error details.
        try:
            body = exc.read(1024).decode("utf-8", errors="replace").strip()
        except Exception:
            body = ""
        safe_body = " ".join(body.split())[:240]
        return None, {
            "status": "ERROR",
            "http_status": exc.code,
            "fetched_at_utc": fetched_at,
            "error": f"HTTP {exc.code}" + (f": {safe_body}" if safe_body else ""),
        }
    except (urllib.error.URLError, TimeoutError, ValueError, UnicodeDecodeError) as exc:
        return None, {
            "status": "ERROR",
            "fetched_at_utc": fetched_at,
            "error": type(exc).__name__ + ": " + str(exc)[:240],
        }
