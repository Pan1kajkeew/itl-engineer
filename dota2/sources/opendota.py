import json
import urllib.request


URL = "https://api.opendota.com/api/proMatches"


def fetch_matches():
    request = urllib.request.Request(URL, headers={"Accept": "application/json", "User-Agent": "ITL-Dota2-Analytics/1.0"})
    try:
        with urllib.request.urlopen(request, timeout=20) as response:
            payload = json.loads(response.read().decode("utf-8"))
        if not isinstance(payload, list):
            raise ValueError("Unexpected OpenDota response shape")
        return {"source": "OpenDota", "status": "OK", "matches": payload}
    except Exception as exc:
        return {"source": "OpenDota", "status": "ERROR", "error": str(exc), "matches": []}
