from .quality import normalize_name, parse_time, evaluate_grade


ALIASES = {
    "team yandex": "team yandex",
    "yandex": "team yandex",
    "team liquid": "team liquid",
    "liquid": "team liquid",
}


def canonical_team(name):
    normalized = normalize_name(name)
    return ALIASES.get(normalized, normalized)


def pandascore_teams(match):
    opponents = match.get("opponents") or []
    names = []
    for item in opponents:
        opponent = item.get("opponent") or {}
        name = canonical_team(opponent.get("name"))
        if name:
            names.append(name)
    return sorted(names)


def opendota_teams(match):
    return sorted(filter(None, [
        canonical_team(match.get("radiant_name")),
        canonical_team(match.get("dire_name")),
    ]))


def pandascore_winner(match):
    team_names = {}
    for item in match.get("opponents") or []:
        opponent = item.get("opponent") or {}
        team_id = opponent.get("id")
        if team_id is not None:
            team_names[team_id] = canonical_team(opponent.get("name"))
    scores = []
    for result in match.get("results") or []:
        team_id = result.get("team_id")
        score = result.get("score")
        if team_id in team_names and score is not None:
            scores.append((team_names[team_id], score))
    if len(scores) != 2 or scores[0][1] == scores[1][1]:
        return None
    return max(scores, key=lambda x: x[1])[0]


def reconcile(panda, open_matches):
    output = []
    for match in panda:
        pteams = pandascore_teams(match)
        if len(pteams) != 2 or not any(t in ("team yandex", "team liquid") for t in pteams):
            continue
        ptime = parse_time(match.get("begin_at"))
        candidates = []
        for od in open_matches:
            ote = opendota_teams(od)
            if ote != pteams:
                continue
            otime = parse_time(od.get("start_time"))
            if ptime and otime and abs((ptime - otime).total_seconds()) <= 30 * 60:
                candidates.append(od)

        conflicts = []
        if len(candidates) > 1:
            conflicts.append("multiple_opendota_candidates")
        candidate = candidates[0] if len(candidates) == 1 else None
        record = {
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
            record.update({
                "opendota_match_id": candidate.get("match_id"),
                "source_count": 2,
                "matched_independent_sources": 2,
                "opendota_radiant": candidate.get("radiant_name"),
                "opendota_dire": candidate.get("dire_name"),
                "opendota_radiant_win": candidate.get("radiant_win"),
                "opendota_duration": candidate.get("duration"),
            })
            p_winner = pandascore_winner(match)
            if p_winner and match.get("status") == "finished":
                o_winner = canonical_team(
                    candidate.get("radiant_name") if candidate.get("radiant_win")
                    else candidate.get("dire_name")
                )
                if p_winner != o_winner:
                    conflicts.append("winner_result_mismatch")
        record["quality_grade"] = evaluate_grade(record)
        output.append(record)
    return output
