from __future__ import annotations

import argparse
import gzip
import json
import math
import os
import time
from collections import defaultdict, deque
from datetime import datetime, timedelta, timezone
from pathlib import Path

from .identity import canonical_team, set_dynamic_teams
from .providers.opendota import fetch_team_matches, fetch_teams
from .quality import parse_time
from .team_universe import normalize_top_teams


LOOKBACK_DAYS = 365
WARMUP_DAYS = 180
REFIT_EVERY_NEW_MAPS = 10
MIN_TOTAL_SAMPLES = 800
MIN_CALIBRATION_SAMPLES = 100
MIN_TEST_SAMPLES = 100
FEATURE_NAMES = ("elo_diff_400", "form_diff_20", "activity_diff_90_log")
HISTORY_FILENAME = "historical/top150_map_history.json.gz"
MODEL_FILENAME = "calibration/model.json"
REPORT_FILENAME = "calibration/report.json"


def _utc_now():
    return datetime.now(timezone.utc)


def _as_bool(value):
    if isinstance(value, bool):
        return value
    if isinstance(value, int) and value in (0, 1):
        return bool(value)
    if isinstance(value, str):
        lowered = value.strip().casefold()
        if lowered in {"true", "1", "yes"}:
            return True
        if lowered in {"false", "0", "no"}:
            return False
    return None


def _team_name(value):
    value = str(value or "").strip()
    if not value:
        return None
    return canonical_team(value) or value


def normalize_team_match(row, tracked_team):
    """Convert one OpenDota team-match row to a canonical map result."""
    if not isinstance(row, dict):
        return None
    match_id = row.get("match_id")
    start_time = row.get("start_time")
    radiant = _as_bool(row.get("radiant"))
    radiant_win = _as_bool(row.get("radiant_win"))
    opponent = _team_name(row.get("opposing_team_name"))
    tracked = _team_name(tracked_team)
    if match_id is None or start_time is None or radiant is None or radiant_win is None:
        return None
    parsed_start = parse_time(start_time)
    if parsed_start is not None:
        start_time = int(parsed_start.timestamp())
    else:
        try:
            start_time = int(start_time)
        except (TypeError, ValueError):
            return None
    if not tracked or not opponent or tracked.casefold() == opponent.casefold():
        return None
    radiant_name, dire_name = (tracked, opponent) if radiant else (opponent, tracked)
    return {
        "match_id": str(match_id),
        "start_time": start_time,
        "radiant_name": radiant_name,
        "dire_name": dire_name,
        "radiant_team_id": str(row.get("team_id") or "") if radiant else str(row.get("opposing_team_id") or ""),
        "dire_team_id": str(row.get("opposing_team_id") or "") if radiant else str(row.get("team_id") or ""),
        "radiant_win": radiant_win,
        "source": "OpenDotaTeamMatches",
    }


def normalize_pro_match(row):
    """Normalize a recent OpenDota pro-match row for incremental history updates."""
    if not isinstance(row, dict):
        return None
    match_id = row.get("match_id")
    start_time = row.get("start_time")
    radiant_win = _as_bool(row.get("radiant_win"))
    radiant = _team_name(row.get("radiant_name") or row.get("radiant_team"))
    dire = _team_name(row.get("dire_name") or row.get("dire_team"))
    if match_id is None or start_time is None or radiant_win is None or not radiant or not dire:
        return None
    try:
        start_time = int(start_time)
    except (TypeError, ValueError):
        return None
    if radiant.casefold() == dire.casefold():
        return None
    return {
        "match_id": str(match_id),
        "start_time": start_time,
        "radiant_name": radiant,
        "dire_name": dire,
        "radiant_team_id": str(row.get("radiant_team_id") or ""),
        "dire_team_id": str(row.get("dire_team_id") or ""),
        "radiant_win": radiant_win,
        "source": "OpenDotaProMatches",
    }


def deduplicate_matches(rows):
    """Deduplicate by match ID and reject contradictory records."""
    selected = {}
    conflicts = set()
    for row in rows:
        if not isinstance(row, dict) or not row.get("match_id"):
            continue
        key = str(row["match_id"])
        normalized = {
            "match_id": key,
            "start_time": int(row["start_time"]),
            "radiant_name": _team_name(row.get("radiant_name")),
            "dire_name": _team_name(row.get("dire_name")),
            "radiant_team_id": str(row.get("radiant_team_id") or ""),
            "dire_team_id": str(row.get("dire_team_id") or ""),
            "radiant_win": _as_bool(row.get("radiant_win")),
            "source": str(row.get("source") or "unknown"),
        }
        if (
            normalized["radiant_name"] is None
            or normalized["dire_name"] is None
            or normalized["radiant_win"] is None
            or normalized["radiant_name"].casefold() == normalized["dire_name"].casefold()
        ):
            continue
        current = selected.get(key)
        if current is None:
            selected[key] = normalized
            continue
        identity_fields = (
            "start_time", "radiant_name", "dire_name", "radiant_win"
        )
        if any(current.get(field) != normalized.get(field) for field in identity_fields):
            conflicts.add(key)
    for key in conflicts:
        selected.pop(key, None)
    result = list(selected.values())
    result.sort(key=lambda row: (row["start_time"], row["match_id"]))
    return result, len(conflicts)


def collect_top150_history(
    teams,
    start_timestamp,
    end_timestamp,
    fetcher=None,
    pause_seconds=2.0,
    sleep_fn=time.sleep,
):
    """Fetch one team's match list per Top-150 entry and keep the warm-up window."""
    fetcher = fetcher or fetch_team_matches
    normalized_rows = []
    errors = []
    successful = 0
    raw_count = 0
    teams = teams if isinstance(teams, list) else []
    for index, team in enumerate(teams):
        team_id = team.get("team_id")
        team_name = team.get("name")
        if not team_id or not team_name:
            errors.append({"team": team_name, "error": "MISSING_TEAM_ID_OR_NAME"})
            continue
        try:
            response = fetcher(team_id)
        except Exception as exc:
            response = {"status": "ERROR", "meta": {"error": type(exc).__name__}}
        if isinstance(response, list):
            source_rows, status = response, "OK"
        elif isinstance(response, dict):
            source_rows = response.get("matches") or []
            status = response.get("status", "UNKNOWN")
        else:
            source_rows, status = [], "INVALID_RESPONSE"
        if status != "OK":
            errors.append({
                "team_id": str(team_id),
                "team": team_name,
                "status": status,
                "meta": response.get("meta", {}) if isinstance(response, dict) else {},
            })
        else:
            successful += 1
        raw_count += len(source_rows) if isinstance(source_rows, list) else 0
        for source_row in source_rows if isinstance(source_rows, list) else []:
            item = normalize_team_match(source_row, team_name)
            if item and start_timestamp <= item["start_time"] <= end_timestamp:
                normalized_rows.append(item)
        if index + 1 < len(teams) and pause_seconds > 0:
            sleep_fn(pause_seconds)

    unique, conflict_count = deduplicate_matches(normalized_rows)
    return {
        "matches": unique,
        "team_count_requested": len(teams),
        "team_count_successful": successful,
        "team_count_failed": len(errors),
        "raw_team_match_rows": raw_count,
        "unique_map_count": len(unique),
        "conflicting_match_ids_dropped": conflict_count,
        "errors": errors[:30],
    }


def _feature_state():
    return {
        "rating": 1500.0,
        "results": deque(maxlen=20),
        "recent_timestamps": deque(),
        "total_maps": 0,
    }


def build_walk_forward_features(matches, training_start, training_end):
    """Build pre-match-only features; maps sharing a timestamp see the same prior state."""
    state = defaultdict(_feature_state)
    rows = []
    ordered, conflicts = deduplicate_matches(matches)
    groups = defaultdict(list)
    for match in ordered:
        groups[int(match["start_time"])].append(match)

    for stamp in sorted(groups):
        time_group = groups[stamp]
        deltas = defaultdict(float)
        # All maps with this timestamp are predicted from exactly the same state.
        for match in time_group:
            radiant = match["radiant_name"]
            dire = match["dire_name"]
            if not radiant or not dire or radiant.casefold() == dire.casefold():
                continue
            r_state, d_state = state[radiant], state[dire]
            horizon = stamp - 90 * 86400
            while r_state["recent_timestamps"] and r_state["recent_timestamps"][0] < horizon:
                r_state["recent_timestamps"].popleft()
            while d_state["recent_timestamps"] and d_state["recent_timestamps"][0] < horizon:
                d_state["recent_timestamps"].popleft()

            if (
                training_start <= stamp <= training_end
                and min(len(r_state["results"]), len(d_state["results"])) >= 3
            ):
                r_form = sum(r_state["results"]) / len(r_state["results"])
                d_form = sum(d_state["results"]) / len(d_state["results"])
                feature = [
                    1.0,
                    (r_state["rating"] - d_state["rating"]) / 400.0,
                    r_form - d_form,
                    (math.log1p(len(r_state["recent_timestamps"])) -
                     math.log1p(len(d_state["recent_timestamps"]))) / 3.0,
                ]
                rows.append({
                    "match_id": match["match_id"],
                    "start_time": stamp,
                    "features": feature,
                    "label": 1 if match["radiant_win"] else 0,
                    "radiant_name": radiant,
                    "dire_name": dire,
                })

            expected_radiant = 1.0 / (
                1.0 + 10.0 ** (
                    (d_state["rating"] - r_state["rating"]) / 400.0
                )
            )
            result_radiant = 1.0 if match["radiant_win"] else 0.0
            change = 24.0 * (result_radiant - expected_radiant)
            deltas[radiant] += change
            deltas[dire] -= change

        # Apply simultaneous Elo changes and record results only after every
        # same-timestamp map has been scored, preventing within-timestamp leakage.
        for team, delta in deltas.items():
            state[team]["rating"] += delta
        for match in sorted(time_group, key=lambda row: row["match_id"]):
            radiant, dire = match["radiant_name"], match["dire_name"]
            result_radiant = 1.0 if match["radiant_win"] else 0.0
            state[radiant]["results"].append(result_radiant)
            state[dire]["results"].append(1.0 - result_radiant)
            state[radiant]["recent_timestamps"].append(stamp)
            state[dire]["recent_timestamps"].append(stamp)
            state[radiant]["total_maps"] += 1
            state[dire]["total_maps"] += 1

    latest_state = {}
    for team, item in state.items():
        results = list(item["results"])
        latest_state[team] = {
            "rating": round(item["rating"], 3),
            "recent_form": round(sum(results) / len(results), 5) if results else None,
            "recent_maps": len(results),
            "maps_seen": item["total_maps"],
            "maps_last_90d": len(item["recent_timestamps"]),
        }
    rows.sort(key=lambda row: (row["start_time"], row["match_id"]))
    return rows, latest_state, conflicts

def _sigmoid(value):
    value = max(-35.0, min(35.0, float(value)))
    return 1.0 / (1.0 + math.exp(-value))


def _dot(a, b):
    return sum(x * y for x, y in zip(a, b))


def _solve_linear_system(matrix, vector):
    size = len(vector)
    augmented = [list(matrix[i]) + [float(vector[i])] for i in range(size)]
    for col in range(size):
        pivot = max(range(col, size), key=lambda row: abs(augmented[row][col]))
        if abs(augmented[pivot][col]) < 1e-12:
            raise ArithmeticError("Singular logistic-regression Hessian")
        augmented[col], augmented[pivot] = augmented[pivot], augmented[col]
        divisor = augmented[col][col]
        for j in range(col, size + 1):
            augmented[col][j] /= divisor
        for row in range(size):
            if row == col:
                continue
            factor = augmented[row][col]
            for j in range(col, size + 1):
                augmented[row][j] -= factor * augmented[col][j]
    return [augmented[i][size] for i in range(size)]


def fit_logistic(features, labels, l2=0.1, max_iterations=80):
    """Small deterministic Newton solver; avoids a heavy ML runtime dependency."""
    if not features or len(features) != len(labels):
        raise ValueError("Non-empty aligned features and labels are required")
    width = len(features[0])
    if width == 0 or any(len(row) != width for row in features):
        raise ValueError("Feature matrix has inconsistent dimensions")
    weights = [0.0] * width
    count = float(len(labels))

    for _ in range(max_iterations):
        gradient = [0.0] * width
        hessian = [[0.0] * width for _ in range(width)]
        for row, label in zip(features, labels):
            probability = _sigmoid(_dot(weights, row))
            error = probability - float(label)
            curvature = max(1e-8, probability * (1.0 - probability))
            for i in range(width):
                gradient[i] += error * row[i]
                for j in range(width):
                    hessian[i][j] += curvature * row[i] * row[j]
        for i in range(width):
            gradient[i] = gradient[i] / count + (l2 * weights[i] if i else 0.0)
            for j in range(width):
                hessian[i][j] /= count
            hessian[i][i] += (l2 if i else 1e-6)

        try:
            step = _solve_linear_system(hessian, gradient)
        except ArithmeticError:
            break
        weights = [weight - delta for weight, delta in zip(weights, step)]
        if max(abs(x) for x in step) < 1e-7:
            break
    return weights


def _log_loss(labels, probabilities):
    eps = 1e-12
    return -sum(
        y * math.log(max(eps, min(1.0 - eps, p))) +
        (1 - y) * math.log(max(eps, min(1.0 - eps, 1.0 - p)))
        for y, p in zip(labels, probabilities)
    ) / max(1, len(labels))


def _metrics(labels, probabilities, bins=10):
    if not labels:
        return {"count": 0}
    count = len(labels)
    brier = sum((p - y) ** 2 for y, p in zip(labels, probabilities)) / count
    logloss = _log_loss(labels, probabilities)
    ece = 0.0
    reliability = []
    for index in range(bins):
        low, high = index / bins, (index + 1) / bins
        members = [
            (y, p) for y, p in zip(labels, probabilities)
            if low <= p < high or (index == bins - 1 and p == 1.0)
        ]
        if not members:
            continue
        avg_p = sum(p for _, p in members) / len(members)
        observed = sum(y for y, _ in members) / len(members)
        ece += len(members) / count * abs(avg_p - observed)
        reliability.append({
            "bin": index,
            "count": len(members),
            "mean_probability": round(avg_p, 6),
            "observed_frequency": round(observed, 6),
        })
    accuracy = sum(
        (p >= 0.5) == bool(y) for y, p in zip(labels, probabilities)
    ) / count
    return {
        "count": count,
        "brier_score": round(brier, 6),
        "log_loss": round(logloss, 6),
        "ece_10_bins": round(ece, 6),
        "accuracy_at_50pct": round(accuracy, 6),
        "mean_probability": round(sum(probabilities) / count, 6),
        "observed_frequency": round(sum(labels) / count, 6),
        "reliability_bins": reliability,
    }


def _fit_platt(raw_logits, labels):
    features = [[1.0, float(value)] for value in raw_logits]
    return fit_logistic(features, labels, l2=0.01)



def split_by_timestamp(rows):
    """Split chronologically without dividing matches that share a timestamp."""
    ordered = sorted(rows, key=lambda row: (row["start_time"], row["match_id"]))
    timestamps = sorted({int(row["start_time"]) for row in ordered})
    if not timestamps:
        return [], [], []
    train_index = max(0, int(len(timestamps) * 0.70) - 1)
    calibration_index = max(train_index, int(len(timestamps) * 0.85) - 1)
    train_end = timestamps[train_index]
    calibration_end = timestamps[calibration_index]
    train = [row for row in ordered if row["start_time"] <= train_end]
    calibration = [
        row for row in ordered if train_end < row["start_time"] <= calibration_end
    ]
    test = [row for row in ordered if row["start_time"] > calibration_end]
    return train, calibration, test


def fit_temporal_calibration(matches, now=None, lookback_days=LOOKBACK_DAYS):
    """Train on older data, calibrate on the next block, and test on the newest block."""
    now_dt = parse_time(now) if now is not None else _utc_now()
    if now_dt is None:
        now_dt = _utc_now()
    end_ts = int(now_dt.timestamp())
    start_ts = int((now_dt - timedelta(days=lookback_days)).timestamp())
    rows, latest_state, conflicts = build_walk_forward_features(
        matches, start_ts, end_ts
    )
    count = len(rows)
    train_rows, calibration_rows, test_rows = split_by_timestamp(rows)

    report = {
        "schema_version": 1,
        "trained_at_utc": now_dt.isoformat(),
        "training_period": {
            "start_utc": datetime.fromtimestamp(start_ts, timezone.utc).isoformat(),
            "end_utc": now_dt.isoformat(),
            "lookback_days": lookback_days,
        },
        "method": "chronological_70_15_15_logistic_then_platt",
        "target": "radiant_map_win",
        "features": list(FEATURE_NAMES),
        "sample_counts": {
            "total": count,
            "train": len(train_rows),
            "calibration": len(calibration_rows),
            "test": len(test_rows),
        },
        "conflicting_match_ids_dropped": conflicts,
        "model_status": "INSUFFICIENT_SAMPLE",
        "numeric_probabilities_allowed": False,
        "quality_gates": {
            "minimum_total_samples": MIN_TOTAL_SAMPLES,
            "minimum_calibration_samples": MIN_CALIBRATION_SAMPLES,
            "minimum_test_samples": MIN_TEST_SAMPLES,
            "maximum_test_ece": 0.10,
            "maximum_test_brier": 0.245,
            "maximum_test_log_loss": 0.69,
            "calibration_slope_range": [0.5, 1.5],
            "calibration_intercept_absolute_max": 0.35,
        },
        "metrics": {},
        "latest_team_state": latest_state,
        "model": None,
        "blockers": [],
    }

    if (
        count < MIN_TOTAL_SAMPLES
        or len(calibration_rows) < MIN_CALIBRATION_SAMPLES
        or len(test_rows) < MIN_TEST_SAMPLES
    ):
        report["blockers"].append(
            "Недостаточно исторических карт для временного train/calibration/test-разбиения."
        )
        return report

    model_weights = fit_logistic(
        [row["features"] for row in train_rows],
        [row["label"] for row in train_rows],
        l2=0.15,
    )
    calibration_logits = [
        _dot(model_weights, row["features"]) for row in calibration_rows
    ]
    calibration_labels = [row["label"] for row in calibration_rows]
    platt_weights = _fit_platt(calibration_logits, calibration_labels)

    test_logits = [_dot(model_weights, row["features"]) for row in test_rows]
    test_labels = [row["label"] for row in test_rows]
    raw_probabilities = [_sigmoid(value) for value in test_logits]
    calibrated_probabilities = [
        _sigmoid(_dot(platt_weights, [1.0, value])) for value in test_logits
    ]
    raw_metrics = _metrics(test_labels, raw_probabilities)
    calibrated_metrics = _metrics(test_labels, calibrated_probabilities)
    calibration_diagnostic = fit_logistic(
        [[1.0, math.log(max(1e-12, p) / max(1e-12, 1.0 - p))]
         for p in calibrated_probabilities],
        test_labels,
        l2=0.01,
    )
    slope = calibration_diagnostic[1]
    intercept = calibration_diagnostic[0]

    gates = report["quality_gates"]
    quality_checks = {
        "test_ece": {
            "value": calibrated_metrics["ece_10_bins"],
            "limit": gates["maximum_test_ece"],
            "passed": calibrated_metrics["ece_10_bins"] <= gates["maximum_test_ece"],
        },
        "test_brier": {
            "value": calibrated_metrics["brier_score"],
            "limit": gates["maximum_test_brier"],
            "passed": calibrated_metrics["brier_score"] <= gates["maximum_test_brier"],
        },
        "test_log_loss": {
            "value": calibrated_metrics["log_loss"],
            "limit": gates["maximum_test_log_loss"],
            "passed": calibrated_metrics["log_loss"] <= gates["maximum_test_log_loss"],
        },
        "holdout_calibration_slope": {
            "value": round(slope, 6),
            "allowed_range": gates["calibration_slope_range"],
            "passed": gates["calibration_slope_range"][0] <= slope <= gates["calibration_slope_range"][1],
        },
        "holdout_calibration_intercept": {
            "value": round(intercept, 6),
            "absolute_limit": gates["calibration_intercept_absolute_max"],
            "passed": abs(intercept) <= gates["calibration_intercept_absolute_max"],
        },
    }
    failed_quality_gates = [
        name for name, check in quality_checks.items() if not check["passed"]
    ]
    passed = not failed_quality_gates
    report["metrics"] = {
        "uncalibrated_holdout": raw_metrics,
        "calibrated_holdout": calibrated_metrics,
        "holdout_calibration_diagnostic": {
            "intercept": round(intercept, 6),
            "slope": round(slope, 6),
        },
        "chance_baseline": _metrics(test_labels, [0.5] * len(test_labels)),
    }
    report["quality_check_results"] = quality_checks
    report["failed_quality_gates"] = failed_quality_gates
    report["model_status"] = "CALIBRATED" if passed else "CALIBRATION_FAILED"
    report["numeric_probabilities_allowed"] = bool(passed)
    report["blockers"] = (
        []
        if passed
        else [
            f"Порог не пройден: {name} = {quality_checks[name]['value']}; "
            f"условие: {quality_checks[name].get('limit', quality_checks[name].get('allowed_range', quality_checks[name].get('absolute_limit')))}."
            for name in failed_quality_gates
        ]
    )
    report["model"] = {
        "base_weights": [round(x, 12) for x in model_weights],
        "platt_weights": [round(x, 12) for x in platt_weights],
        "feature_names": list(FEATURE_NAMES),
        "train_end_utc": datetime.fromtimestamp(
            train_rows[-1]["start_time"], timezone.utc
        ).isoformat(),
        "calibration_end_utc": datetime.fromtimestamp(
            calibration_rows[-1]["start_time"], timezone.utc
        ).isoformat(),
        "test_start_utc": datetime.fromtimestamp(
            test_rows[0]["start_time"], timezone.utc
        ).isoformat(),
        "train_match_ids": len(train_rows),
        "calibration_match_ids": len(calibration_rows),
        "test_match_ids": len(test_rows),
    }
    return report


def predict_map_probability(model_report, team_radiant, team_dire):
    """Return a calibrated Radiant win estimate only after all quality gates pass."""
    if not isinstance(model_report, dict) or model_report.get("model_status") != "CALIBRATED":
        return {"status": "WAIT_MODEL_NOT_CALIBRATED", "probability": None}
    model = model_report.get("model") or {}
    weights = model.get("base_weights") or []
    platt = model.get("platt_weights") or []
    states = model_report.get("latest_team_state") or {}
    r_name, d_name = _team_name(team_radiant), _team_name(team_dire)
    r_state, d_state = states.get(r_name), states.get(d_name)
    if not r_state or not d_state or min(r_state.get("maps_seen", 0), d_state.get("maps_seen", 0)) < 3:
        return {"status": "WAIT_INSUFFICIENT_TEAM_HISTORY", "probability": None}
    r_form = r_state.get("recent_form")
    d_form = d_state.get("recent_form")
    if r_form is None or d_form is None:
        return {"status": "WAIT_INSUFFICIENT_TEAM_HISTORY", "probability": None}
    features = [
        1.0,
        (r_state["rating"] - d_state["rating"]) / 400.0,
        r_form - d_form,
        (math.log1p(r_state.get("maps_last_90d", 0)) -
         math.log1p(d_state.get("maps_last_90d", 0))) / 3.0,
    ]
    raw_logit = _dot(weights, features)
    probability = _sigmoid(_dot(platt, [1.0, raw_logit]))
    return {
        "status": "CALIBRATED",
        "market": "map_winner",
        "radiant_team": r_name,
        "dire_team": d_name,
        "radiant_win_probability": round(probability, 6),
        "dire_win_probability": round(1.0 - probability, 6),
        "feature_values": {
            "elo_diff_400": round(features[1], 6),
            "form_diff_20": round(features[2], 6),
            "activity_diff_90_log": round(features[3], 6),
        },
        "model_role": "independent_pre_match_baseline",
        "bookmaker_data_used": False,
    }


def _paths(data_dir=None):
    root = Path(data_dir or os.getenv("DATA_DIR", "data/runtime"))
    return (
        root / HISTORY_FILENAME,
        root / MODEL_FILENAME,
        root / REPORT_FILENAME,
    )


def _write_gzip_json(path, payload):
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    with gzip.open(temporary, "wt", encoding="utf-8") as stream:
        json.dump(payload, stream, ensure_ascii=False, separators=(",", ":"))
    temporary.replace(path)


def _read_gzip_json(path):
    with gzip.open(path, "rt", encoding="utf-8") as stream:
        return json.load(stream)


def _write_json(path, payload):
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    temporary.replace(path)


def run_initial_backfill(
    data_dir=None,
    lookback_days=LOOKBACK_DAYS,
    warmup_days=WARMUP_DAYS,
    team_limit=150,
    pause_seconds=1.2,
    now=None,
    team_fetcher=None,
    match_fetcher=None,
    sleep_fn=time.sleep,
):
    """Build the initial 365-day Top-150 dataset plus a 180-day feature warm-up."""
    now_dt = parse_time(now) if now is not None else _utc_now()
    if now_dt is None:
        now_dt = _utc_now()
    end_ts = int(now_dt.timestamp())
    training_start = now_dt - timedelta(days=lookback_days)
    warmup_start = training_start - timedelta(days=warmup_days)
    team_fetcher = team_fetcher or fetch_teams
    response = team_fetcher()
    raw_teams = response.get("teams") if isinstance(response, dict) else None
    teams = normalize_top_teams(raw_teams, limit=team_limit, now=now_dt)
    if not teams:
        meta = response.get("meta", {}) if isinstance(response, dict) else {}
        status = response.get("status", "INVALID_RESPONSE") if isinstance(response, dict) else "INVALID_RESPONSE"
        raise RuntimeError(
            "OpenDota /teams returned no valid rated teams "
            f"(status={status}, http_status={meta.get('http_status')}, "
            f"error={meta.get('error')}, payload_type={type(raw_teams).__name__})"
        )
    set_dynamic_teams(teams)

    collected = collect_top150_history(
        teams,
        int(warmup_start.timestamp()),
        end_ts,
        fetcher=match_fetcher,
        pause_seconds=pause_seconds,
        sleep_fn=sleep_fn,
    )
    dataset = {
        "schema_version": 1,
        "source": "OpenDota /teams and /teams/{team_id}/matches",
        "created_at_utc": now_dt.isoformat(),
        "training_start_utc": training_start.isoformat(),
        "warmup_start_utc": warmup_start.isoformat(),
        "training_end_utc": now_dt.isoformat(),
        "lookback_days": lookback_days,
        "warmup_days": warmup_days,
        "top_team_count": len(teams),
        "top_teams": teams,
        "collection": {key: value for key, value in collected.items() if key != "matches"},
        "matches": collected["matches"],
    }
    rows_path, model_path, report_path = _paths(data_dir)
    _write_gzip_json(rows_path, dataset)
    report = fit_temporal_calibration(
        dataset["matches"], now=now_dt, lookback_days=lookback_days
    )
    report["dataset"] = dataset["collection"] | {
        "top_team_count": len(teams),
        "lookback_days": lookback_days,
        "warmup_days": warmup_days,
        "maps_including_warmup": len(dataset["matches"]),
        "training_start_utc": training_start.isoformat(),
        "warmup_start_utc": warmup_start.isoformat(),
    }
    _write_json(model_path, report.get("model") or {})
    _write_json(report_path, report)
    return report


def update_from_recent_pro_matches(
    data_dir,
    pro_matches,
    store=None,
    now=None,
    refit_interval=REFIT_EVERY_NEW_MAPS,
):
    """Merge newly completed pro maps and refit only after each 10 new outcomes."""
    history_path, model_path, report_path = _paths(data_dir)
    if not history_path.exists():
        return {
            "model_status": "NOT_INITIALIZED",
            "numeric_probabilities_allowed": False,
            "new_maps_since_last_fit": 0,
            "blockers": ["Сначала требуется первичная историческая загрузка Top-150."],
        }
    dataset = _read_gzip_json(history_path)
    now_dt = parse_time(now) if now is not None else _utc_now()
    if now_dt is None:
        now_dt = _utc_now()
    warmup_start = parse_time(dataset.get("warmup_start_utc"))
    training_end = int(now_dt.timestamp())
    warmup_start_ts = int(warmup_start.timestamp()) if warmup_start else training_end - (LOOKBACK_DAYS + WARMUP_DAYS) * 86400

    existing = dataset.get("matches") or []
    existing_ids = {str(row.get("match_id")) for row in existing}
    top_team_names = {
        str(_team_name(item.get("name")) or "").casefold()
        for item in (dataset.get("top_teams") or [])
        if isinstance(item, dict) and item.get("name")
    }
    additions = []
    for raw in pro_matches if isinstance(pro_matches, list) else []:
        row = normalize_pro_match(raw)
        if not row or row["match_id"] in existing_ids:
            continue
        if top_team_names and not (
            row["radiant_name"].casefold() in top_team_names
            or row["dire_name"].casefold() in top_team_names
        ):
            continue
        if warmup_start_ts <= row["start_time"] <= training_end:
            additions.append(row)
            existing_ids.add(row["match_id"])
    if additions:
        merged, conflicts = deduplicate_matches([*existing, *additions])
        dataset["matches"] = merged
        dataset["collection"]["incremental_conflicts_dropped"] = (
            dataset["collection"].get("incremental_conflicts_dropped", 0) + conflicts
        )
        dataset["collection"]["incremental_maps_added"] = (
            dataset["collection"].get("incremental_maps_added", 0) + len(additions)
        )
        dataset["updated_at_utc"] = now_dt.isoformat()
        _write_gzip_json(history_path, dataset)

    new_since_fit = int(store.get_state("calibration_new_maps_since_fit", 0) or 0) if store else 0
    new_since_fit += len(additions)
    previous_report = {}
    if report_path.exists():
        try:
            previous_report = json.loads(report_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            previous_report = {}
    did_refit = new_since_fit >= max(1, int(refit_interval))
    report = previous_report
    if did_refit:
        report = fit_temporal_calibration(
            dataset["matches"], now=now_dt,
            lookback_days=int(dataset.get("lookback_days", LOOKBACK_DAYS)),
        )
        report["dataset"] = {
            **(dataset.get("collection") or {}),
            "top_team_count": dataset.get("top_team_count"),
            "maps_including_warmup": len(dataset.get("matches") or []),
            "incremental_maps_added_total": (dataset.get("collection") or {}).get("incremental_maps_added", 0),
        }
        _write_json(model_path, report.get("model") or {})
        _write_json(report_path, report)
        new_since_fit = 0
        if store:
            store.set_state("calibration_last_fit_at_utc", now_dt.isoformat())
            store.set_state("calibration_last_fit_match_count", len(dataset["matches"]))
    if store:
        store.set_state("calibration_new_maps_since_fit", new_since_fit)

    if not report:
        report = {
            "model_status": "NOT_INITIALIZED",
            "numeric_probabilities_allowed": False,
            "blockers": ["Отчёт калибровки ещё не создан."],
        }
    return {
        "model_status": report.get("model_status", "NOT_CALIBRATED"),
        "numeric_probabilities_allowed": report.get("numeric_probabilities_allowed", False),
        "sample_counts": report.get("sample_counts", {}),
        "metrics": report.get("metrics", {}),
        "failed_quality_gates": report.get("failed_quality_gates", []),
        "quality_check_results": report.get("quality_check_results", {}),
        "new_maps_added_this_cycle": len(additions),
        "new_maps_since_last_fit": new_since_fit,
        "refit_triggered": did_refit,
        "blockers": report.get("blockers", []),
        "trained_at_utc": report.get("trained_at_utc"),
    }


def main():
    parser = argparse.ArgumentParser(description="Top-150 historical Dota 2 calibration")
    parser.add_argument("--data-dir", default=None)
    parser.add_argument("--lookback-days", type=int, default=LOOKBACK_DAYS)
    parser.add_argument("--warmup-days", type=int, default=WARMUP_DAYS)
    parser.add_argument("--team-limit", type=int, default=150)
    parser.add_argument("--pause-seconds", type=float, default=2.0)
    args = parser.parse_args()
    report = run_initial_backfill(
        data_dir=args.data_dir,
        lookback_days=args.lookback_days,
        warmup_days=args.warmup_days,
        team_limit=args.team_limit,
        pause_seconds=args.pause_seconds,
    )
    print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
