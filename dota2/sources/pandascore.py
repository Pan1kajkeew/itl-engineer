import os
import urllib.error
import urllib.parse
import urllib.request
import json


BASE_URL = "https://api.pandascore.co/dota2/matches"


def fetch_matches(per_page=100):
    token = os.getenv("PANDASCORE_TOKEN")
    if not token:
        return {"source": "PandaScore", "status": "SKIPPED_NO_TOKEN", "matches": []}

    query = urllib.parse.urlencode({"per_page": min(max(per_page, 1), 100), "sort": "begin_at"})
    request = urllib.request.Request(
        f"{BASE_URL}?{query}",
        headers={"Authorization": f"Bearer {token}", "Accept": "application/json"},
    )
    try:
        with urllib.request.urlopen(request, timeout=20) as response:
            payload = json.loads(response.read().decode("utf-8"))
        if not isinstance(payload, list):
            raise ValueError("Unexpected PandaScore response shape")
        return {"source": "PandaScore", "status": "OK", "matches": payload}
    except (urllib.error.URLError, TimeoutError, ValueError, json.JSONDecodeError) as exc:
        return {"source": "PandaScore", "status": "ERROR", "error": str(exc), "matches": []}
