from __future__ import annotations

from datetime import datetime
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit


TRACKING_QUERY_KEYS = {"fbclid", "gclid", "mc_cid", "mc_eid"}
PHOTO_VERIFIED = "VERIFIED"
PHOTO_PENDING = "PENDING"
PHOTO_REJECTED = "REJECTED"
PLAYER_PLACEHOLDER = "/assets/players/player-placeholder.svg"


def _text(value: object) -> str:
    return str(value or "").strip()


def _is_https_url(value: object) -> bool:
    try:
        parts = urlsplit(_text(value))
        return parts.scheme.lower() == "https" and bool(parts.netloc)
    except ValueError:
        return False


def canonical_media_url(value: object) -> str | None:
    """Canonicalize an image URL for duplicate detection, not for fetching."""
    raw = _text(value)
    if not _is_https_url(raw):
        return None
    parts = urlsplit(raw)
    host = (parts.hostname or "").lower()
    if not host:
        return None
    try:
        port = parts.port
    except ValueError:
        return None
    netloc = host if port in (None, 443) else f"{host}:{port}"
    query = [
        (key, val)
        for key, val in parse_qsl(parts.query, keep_blank_values=True)
        if key.lower() not in TRACKING_QUERY_KEYS
        and not key.lower().startswith("utm_")
    ]
    query.sort()
    return urlunsplit(("https", netloc, parts.path or "/", urlencode(query, doseq=True), ""))


def _verified_photo_url(player: dict) -> str | None:
    photo = player.get("photo")
    if not isinstance(photo, dict):
        return None
    if _text(photo.get("verification_status")).upper() != PHOTO_VERIFIED:
        return None
    url = _text(photo.get("url"))
    if not _is_https_url(url):
        return None
    if not _is_https_url(photo.get("source_url")) or not _text(photo.get("source_name")):
        return None
    try:
        verified_at = datetime.fromisoformat(_text(photo.get("verified_at_utc")).replace("Z", "+00:00"))
    except ValueError:
        return None
    if verified_at.tzinfo is None:
        return None
    return url


def _perceptual_hash_match(left: str, right: str) -> bool:
    """Treat exact pHash and very small Hamming distances as the same portrait."""
    if left == right:
        return True
    if len(left) != len(right) or not left:
        return False
    if any(ch not in "0123456789abcdef" for ch in left + right):
        return False
    try:
        return (int(left, 16) ^ int(right, 16)).bit_count() <= 4
    except ValueError:
        return False


def _player_groups(team: dict):
    return (
        ("players", team.get("players", [])),
        ("legacy_players", team.get("legacy_players", [])),
    )


def player_photo_url(
    player: dict,
    placeholder_url: str = PLAYER_PLACEHOLDER,
) -> str:
    """Return a photo only after its identity/source checks have been recorded."""
    if not isinstance(player, dict):
        return placeholder_url
    return _verified_photo_url(player) or placeholder_url


def player_photo_urls(payload: object, placeholder_url: str = PLAYER_PLACEHOLDER) -> dict[str, str]:
    """
    Return a safe player_id -> photo URL map for all current and legacy rosters.

    The first unique verified portrait is retained. Any later URL/hash collision
    is replaced by a placeholder, preventing repeated photos in the UI.
    """
    if not isinstance(payload, dict) or not isinstance(payload.get("teams"), list):
        return {}

    validation = validate_media_registry(payload)
    duplicate_paths = {
        item.get("path")
        for item in validation.get("errors", [])
        if item.get("code") == "DUPLICATE_PLAYER_PHOTO"
    }

    result: dict[str, str] = {}
    for team_index, team in enumerate(payload["teams"]):
        if not isinstance(team, dict):
            continue
        for collection_name, players in _player_groups(team):
            if not isinstance(players, list):
                continue
            for player_index, player in enumerate(players):
                if not isinstance(player, dict):
                    continue
                player_id = _text(player.get("player_id"))
                if not player_id or player_id in result:
                    continue
                photo_path = f"$.teams[{team_index}].{collection_name}[{player_index}].photo"
                if photo_path in duplicate_paths:
                    result[player_id] = placeholder_url
                else:
                    result[player_id] = _verified_photo_url(player) or placeholder_url
    return result


def validate_media_registry(payload: object) -> dict:
    """
    Validate team/player identities and media for a complete Top-10 catalog.

    Player portraits must be unique across current and legacy rosters by
    canonical URL, binary SHA-256, or exact/near perceptual hash. An unverified
    portrait is never eligible for display.
    """
    errors: list[dict] = []
    warnings: list[dict] = []

    def issue(target: list[dict], code: str, path: str, message: str) -> None:
        target.append({"code": code, "path": path, "message": message})

    if not isinstance(payload, dict):
        issue(errors, "INVALID_ROOT", "$", "Registry root must be an object.")
        return {"valid": False, "errors": errors, "warnings": warnings}

    teams = payload.get("teams")
    if not isinstance(teams, list):
        issue(errors, "INVALID_TEAMS", "$.teams", "teams must be an array.")
        return {"valid": False, "errors": errors, "warnings": warnings}

    seen_team_ids: set[str] = set()
    seen_player_ids: dict[str, str] = {}
    seen_photo_fingerprints: dict[tuple[str, str], str] = {}
    seen_perceptual_hashes: list[tuple[str, str]] = []

    for team_index, team in enumerate(teams):
        team_path = f"$.teams[{team_index}]"
        if not isinstance(team, dict):
            issue(errors, "INVALID_TEAM", team_path, "Team entry must be an object.")
            continue

        team_id = _text(team.get("team_id"))
        team_name = _text(team.get("name"))
        if not team_id:
            issue(errors, "MISSING_TEAM_ID", team_path, "team_id is required.")
        elif team_id in seen_team_ids:
            issue(errors, "DUPLICATE_TEAM_ID", f"{team_path}.team_id", f"Duplicate team_id: {team_id}.")
        else:
            seen_team_ids.add(team_id)

        if not team_name:
            issue(errors, "MISSING_TEAM_NAME", team_path, "Team name is required.")

        for asset_name in ("logo", "banner"):
            asset = team.get(asset_name)
            asset_path = f"{team_path}.{asset_name}"
            if not isinstance(asset, dict) or not _text(asset.get("url")):
                issue(warnings, "TEAM_ASSET_PENDING", asset_path, f"{asset_name} is not collected yet.")
            else:
                if not _is_https_url(asset.get("url")):
                    issue(errors, "INVALID_TEAM_ASSET_URL", f"{asset_path}.url", "Team asset URL must use HTTPS.")
                if _text(asset.get("verification_status")).upper() != PHOTO_VERIFIED:
                    issue(warnings, "TEAM_ASSET_UNVERIFIED", asset_path, f"{asset_name} is not verified.")

        for collection_name, players in _player_groups(team):
            collection_path = f"{team_path}.{collection_name}"
            if not isinstance(players, list):
                issue(errors, "INVALID_PLAYERS", collection_path, "Player collection must be an array.")
                continue

            for player_index, player in enumerate(players):
                player_path = f"{collection_path}[{player_index}]"
                if not isinstance(player, dict):
                    issue(errors, "INVALID_PLAYER", player_path, "Player entry must be an object.")
                    continue

                player_id = _text(player.get("player_id"))
                nickname = _text(player.get("nickname"))
                if not player_id:
                    issue(errors, "MISSING_PLAYER_ID", player_path, "Stable player_id is required.")
                elif player_id in seen_player_ids:
                    issue(
                        errors,
                        "DUPLICATE_PLAYER_ID",
                        f"{player_path}.player_id",
                        f"player_id already exists at {seen_player_ids[player_id]}.",
                    )
                else:
                    seen_player_ids[player_id] = player_path

                if not nickname:
                    issue(errors, "MISSING_NICKNAME", player_path, "In-game nickname is required.")

                real_name = player.get("real_name")
                if not isinstance(real_name, dict) or not (
                    _text(real_name.get("first_name")) and _text(real_name.get("last_name"))
                ):
                    issue(
                        warnings,
                        "REAL_NAME_PENDING",
                        f"{player_path}.real_name",
                        "Real first/last name has not been confirmed.",
                    )

                photo = player.get("photo")
                if not isinstance(photo, dict):
                    issue(warnings, "PLAYER_PHOTO_PENDING", f"{player_path}.photo", "No verified portrait.")
                    continue

                status = _text(photo.get("verification_status")).upper()
                if status != PHOTO_VERIFIED:
                    issue(
                        warnings,
                        "PLAYER_PHOTO_NOT_VERIFIED",
                        f"{player_path}.photo",
                        "Unverified/rejected portraits are replaced with the placeholder.",
                    )
                    continue

                image_url = _text(photo.get("url"))
                source_url = _text(photo.get("source_url"))
                source_name = _text(photo.get("source_name"))
                verified_at = _text(photo.get("verified_at_utc"))
                if not _is_https_url(image_url):
                    issue(errors, "INVALID_PLAYER_PHOTO_URL", f"{player_path}.photo.url", "Verified photo needs an HTTPS URL.")
                    continue
                if not _is_https_url(source_url) or not source_name:
                    issue(errors, "MISSING_PHOTO_SOURCE", f"{player_path}.photo", "Verified photo needs source_url and source_name.")
                try:
                    parsed_verified_at = datetime.fromisoformat(verified_at.replace("Z", "+00:00"))
                    if parsed_verified_at.tzinfo is None:
                        raise ValueError("timezone is required")
                except (TypeError, ValueError):
                    issue(
                        errors,
                        "INVALID_PHOTO_VERIFIED_AT",
                        f"{player_path}.photo.verified_at_utc",
                        "Use a timezone-aware ISO-8601 timestamp.",
                    )

                fingerprints: list[tuple[str, str]] = []
                canonical_url = canonical_media_url(image_url)
                if canonical_url:
                    fingerprints.append(("url", canonical_url))
                sha256 = _text(photo.get("sha256")).lower()
                if sha256:
                    fingerprints.append(("sha256", sha256))
                perceptual_hash = _text(photo.get("perceptual_hash")).lower().replace(" ", "")
                if perceptual_hash:
                    fingerprints.append(("perceptual_hash", perceptual_hash))

                if not fingerprints:
                    issue(
                        errors,
                        "MISSING_PHOTO_FINGERPRINT",
                        f"{player_path}.photo",
                        "Add URL, SHA-256, or perceptual hash fingerprint.",
                    )

                for fingerprint in fingerprints:
                    previous_path = seen_photo_fingerprints.get(fingerprint)
                    if previous_path:
                        issue(
                            errors,
                            "DUPLICATE_PLAYER_PHOTO",
                            f"{player_path}.photo",
                            f"Portrait duplicates the photo recorded at {previous_path} ({fingerprint[0]} match).",
                        )
                    else:
                        seen_photo_fingerprints[fingerprint] = f"{player_path}.photo"

                if perceptual_hash:
                    near_match = next(
                        (
                            (previous_hash, previous_path)
                            for previous_hash, previous_path in seen_perceptual_hashes
                            if _perceptual_hash_match(perceptual_hash, previous_hash)
                        ),
                        None,
                    )
                    if near_match:
                        previous_hash, previous_path = near_match
                        if perceptual_hash != previous_hash:
                            issue(
                                errors,
                                "DUPLICATE_PLAYER_PHOTO",
                                f"{player_path}.photo",
                                f"Portrait is visually near-identical to the photo recorded at {previous_path} (perceptual hash match).",
                            )
                    else:
                        seen_perceptual_hashes.append((perceptual_hash, f"{player_path}.photo"))

    verified_photo_count = sum(
        1
        for team in teams
        if isinstance(team, dict)
        for _collection_name, players in _player_groups(team)
        if isinstance(players, list)
        for player in players
        if isinstance(player, dict) and _verified_photo_url(player)
    )

    return {
        "valid": not errors,
        "errors": errors,
        "warnings": warnings,
        "team_count": len(teams),
        "player_count": len(seen_player_ids),
        "verified_player_photo_count": verified_photo_count,
    }
