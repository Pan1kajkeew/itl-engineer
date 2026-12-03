from datetime import timedelta
from .quality import normalize_name, parse_time, evaluate_grade


ALIASES = {
    "team yandex": "team yandex",
    "yandex": "team yandex",
    "team liquid": "team liquid",
    "liquid": "team liquid",
}


def tracked(name):
    return ALIASES.get(normalize_name(name))


def pandascore_teams(match):
    opponents = match.get("opponents") or []
    names = []
    for item in opponents:
        opponent = item.get("opponent") or {}
        name = tracked(opponent.get("name"))
        if name:
            names.append(name)
    return sorted(set(names))


def opendota_teams(match):
    return sorted(set(filter(None, [tracked(match.get("radiant_name")), tracked(match.get("dire_name"))])))


def reconcile(panda, open_matches):
    output = []
    for match in panda:
        pteams = pandascore_teams(match)
        if not pteams:
            continue
        ptime = parse_time(match.get("begin_at"))
        candidates = []
        for od in open_matches:
            ote = opendota_teams(od)
            if ote != pteams:
                continue
            otime = parse_time(od.get("start_time"))
            if ptime and otime and abs((ptime - otime).total_seconds()) <= 3 * 3600:
                candidates.append(od)

        conflicts = []
        if len(candidates) > 1:
            conflicts.append("multiple_opendota_candidates")
        candidate = candidates[0] if len(candidates) == 1 else None
        result = {
            "pandascore_id": match.get("id"),
            "name": match.get("name"),
            "teams": pteams,
            "start_time": match.get("begin_at"),
            "status": match.get("status"),
            "source_count": 1,
            "matched_independent_sources": 0,
            "conflicts": conflicts,
        }
        if candidate:
            result["opendota_match_id"] = candidate.get("match_id")
            result["source_count"] = 2
            result["matched_independent_sources"] = 2
            result["opendota_radiant"] = candidate.get("radiant_name")
            result["opendota_dire"] = candidate.get("dire_name")
            result["opendota_radiant_win"] = candidate.get("radiant_win")
            result["opendota_duration"] = candidate.get("duration")
        result["quality_grade"] = evaluate_grade(result)
        output.append(result)
    return output
