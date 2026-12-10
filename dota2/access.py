from __future__ import annotations

import os
import re
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

from .sqlite_db import connect_sqlite


def _db_path(path=None):
    if path:
        return Path(path)
    return Path(os.getenv("DATA_DIR", "data/runtime")) / "dota2.sqlite3"


def _connect(path=None):
    db_path = _db_path(path)
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = connect_sqlite(db_path)
    conn.row_factory = sqlite3.Row
    return conn


def utc_now():
    return datetime.now(timezone.utc).isoformat()


def normalize_phone(value):
    digits = re.sub(r"\D", "", str(value or ""))
    if len(digits) == 11 and digits.startswith("8"):
        digits = "7" + digits[1:]
    if len(digits) == 11 and digits.startswith("7"):
        return "+" + digits
    return "+" + digits if len(digits) >= 10 else ""


def initialize_auth(path=None):
    with _connect(path) as db:
        db.execute("""
            CREATE TABLE IF NOT EXISTS telegram_users (
                telegram_user_id INTEGER PRIMARY KEY,
                chat_id TEXT NOT NULL,
                phone_e164 TEXT NOT NULL,
                display_name TEXT NOT NULL,
                role TEXT NOT NULL DEFAULT 'user',
                status TEXT NOT NULL DEFAULT 'pending',
                created_at_utc TEXT NOT NULL,
                updated_at_utc TEXT NOT NULL,
                approved_by INTEGER
            )
        """)
        db.execute("CREATE INDEX IF NOT EXISTS idx_telegram_users_chat ON telegram_users(chat_id)")
        db.execute("CREATE INDEX IF NOT EXISTS idx_telegram_users_status ON telegram_users(status, role)")


def get_user(telegram_user_id, path=None):
    initialize_auth(path)
    with _connect(path) as db:
        row = db.execute(
            "SELECT * FROM telegram_users WHERE telegram_user_id=?",
            (int(telegram_user_id),),
        ).fetchone()
    return dict(row) if row else None


def get_user_by_chat(chat_id, path=None):
    initialize_auth(path)
    with _connect(path) as db:
        row = db.execute(
            "SELECT * FROM telegram_users WHERE chat_id=? AND status='approved' ORDER BY role='admin' DESC LIMIT 1",
            (str(chat_id),),
        ).fetchone()
    return dict(row) if row else None


def is_authorized(chat_id, path=None):
    return get_user_by_chat(chat_id, path) is not None


def is_admin(chat_id, path=None):
    user = get_user_by_chat(chat_id, path)
    return bool(user and user.get("role") == "admin")


def register_contact(telegram_user_id, chat_id, phone, display_name, bootstrap_admin_phone, path=None):
    initialize_auth(path)
    normalized = normalize_phone(phone)
    if not normalized:
        return "INVALID_PHONE", None

    existing = get_user(telegram_user_id, path)
    if existing and existing["status"] == "blocked":
        return "BLOCKED", existing

    if existing and existing["status"] == "approved":
        return "ALREADY_APPROVED", existing

    is_bootstrap_admin = (
        bool(bootstrap_admin_phone)
        and normalized == normalize_phone(bootstrap_admin_phone)
    )
    role = "admin" if is_bootstrap_admin else "user"
    status = "approved" if is_bootstrap_admin else "pending"
    now = utc_now()

    with _connect(path) as db:
        db.execute("""
            INSERT INTO telegram_users (
                telegram_user_id, chat_id, phone_e164, display_name, role, status,
                created_at_utc, updated_at_utc, approved_by
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(telegram_user_id) DO UPDATE SET
                chat_id=excluded.chat_id,
                phone_e164=excluded.phone_e164,
                display_name=excluded.display_name,
                role=excluded.role,
                status=excluded.status,
                updated_at_utc=excluded.updated_at_utc,
                approved_by=excluded.approved_by
        """, (
            int(telegram_user_id), str(chat_id), normalized, str(display_name or ""),
            role, status, now, now, int(telegram_user_id) if is_bootstrap_admin else None,
        ))
    return ("ADMIN_BOOTSTRAPPED" if is_bootstrap_admin else "PENDING"), get_user(telegram_user_id, path)


def approve_user(telegram_user_id, admin_user_id, path=None):
    initialize_auth(path)
    now = utc_now()
    with _connect(path) as db:
        cursor = db.execute("""
            UPDATE telegram_users
            SET status='approved', role='user', approved_by=?, updated_at_utc=?
            WHERE telegram_user_id=? AND status='pending'
        """, (int(admin_user_id), now, int(telegram_user_id)))
        return cursor.rowcount == 1


def reject_user(telegram_user_id, admin_user_id, path=None):
    initialize_auth(path)
    now = utc_now()
    with _connect(path) as db:
        cursor = db.execute("""
            UPDATE telegram_users
            SET status='blocked', role='user', approved_by=?, updated_at_utc=?
            WHERE telegram_user_id=? AND status='pending'
        """, (int(admin_user_id), now, int(telegram_user_id)))
        return cursor.rowcount == 1


def set_user_status(telegram_user_id, status, path=None):
    if status not in {"approved", "blocked", "pending"}:
        raise ValueError("Unsupported user status")
    initialize_auth(path)
    with _connect(path) as db:
        cursor = db.execute(
            "UPDATE telegram_users SET status=?, updated_at_utc=? WHERE telegram_user_id=? AND role!='admin'",
            (status, utc_now(), int(telegram_user_id)),
        )
        return cursor.rowcount == 1


def list_users(status=None, path=None):
    initialize_auth(path)
    with _connect(path) as db:
        if status:
            rows = db.execute(
                "SELECT * FROM telegram_users WHERE status=? ORDER BY created_at_utc",
                (status,),
            ).fetchall()
        else:
            rows = db.execute(
                "SELECT * FROM telegram_users ORDER BY role DESC, status, created_at_utc"
            ).fetchall()
    return [dict(row) for row in rows]


def admin_chat_ids(path=None):
    return [
        row["chat_id"] for row in list_users(status="approved", path=path)
        if row.get("role") == "admin"
    ]


def authorized_chat_ids(path=None):
    return [
        row["chat_id"] for row in list_users(status="approved", path=path)
    ]
