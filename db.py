"""Chinook database bootstrap and customer identity verification."""
from __future__ import annotations

import os
import re
import sqlite3
import time
import hashlib
from pathlib import Path
from threading import Lock

import requests
from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine

CHINOOK_SQL_URL = (
    "https://raw.githubusercontent.com/lerocha/chinook-database/"
    "master/ChinookDatabase/DataSources/Chinook_Sqlite.sql"
)
BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = Path(os.getenv("MUSIC_STORE_DATA_DIR", BASE_DIR / "data"))
DB_PATH = DATA_DIR / "chinook.sqlite"
_DOWNLOAD_LOCK = Lock()
_ATTEMPT_LOCK = Lock()
_FAILED_ATTEMPTS: dict[str, list[float]] = {}
MAX_FAILED_ATTEMPTS = 5
ATTEMPT_WINDOW_SECONDS = 600


def _build_database() -> None:
    """Create a local SQLite database once; subsequent startups are offline."""
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    if DB_PATH.exists() and DB_PATH.stat().st_size > 0:
        return
    with _DOWNLOAD_LOCK:
        if DB_PATH.exists() and DB_PATH.stat().st_size > 0:
            return
        response = requests.get(CHINOOK_SQL_URL, timeout=(5, 30))
        response.raise_for_status()
        temp_path = DB_PATH.with_suffix(".tmp")
        try:
            conn = sqlite3.connect(temp_path)
            try:
                conn.executescript(response.text)
            finally:
                conn.close()
            temp_path.replace(DB_PATH)
        finally:
            if temp_path.exists():
                temp_path.unlink()


def init_chinook_db() -> Engine:
    """Initialize Chinook from a persistent local file, downloading only once."""
    try:
        _build_database()
    except Exception as exc:
        if not DB_PATH.exists():
            raise RuntimeError(
                "Could not initialize the Chinook database. Check internet access "
                "for the first run, or provide an existing data/chinook.sqlite file."
            ) from exc
    return create_engine(
        f"sqlite:///{DB_PATH}",
        connect_args={"check_same_thread": False, "timeout": 30},
        pool_pre_ping=True,
    )


ENGINE = init_chinook_db()


def normalize_phone(phone_str: str) -> str:
    """Normalize phone numbers to digits only."""
    return re.sub(r"\D", "", phone_str or "")


def _split_identity_factors(identifier: str) -> tuple[str, str]:
    """Accept two factors separated by a comma, pipe, or semicolon."""
    parts = [part.strip() for part in re.split(r"[,|;]", identifier or "", maxsplit=1)]
    if len(parts) != 2 or not all(parts):
        return "", ""
    return parts[0], parts[1]


def verify_customer_identity(identifier: str) -> int | None:
    """Verify using two exact factors: CustomerId + email/phone, or email + phone.

    A single public identifier is deliberately insufficient. Phone matching is exact
    after digit normalization; substring matches are never accepted.
    """
    first, second = _split_identity_factors(identifier)
    if not first:
        return None

    attempt_key = hashlib.sha256(identifier.strip().lower().encode("utf-8")).hexdigest()
    now = time.monotonic()
    with _ATTEMPT_LOCK:
        recent = [t for t in _FAILED_ATTEMPTS.get(attempt_key, []) if now - t < ATTEMPT_WINDOW_SECONDS]
        _FAILED_ATTEMPTS[attempt_key] = recent
        if len(recent) >= MAX_FAILED_ATTEMPTS:
            return None

    email_candidates = [v for v in (first, second) if "@" in v]
    id_candidates = [v for v in (first, second) if v.isdigit()]
    phone_candidates = [v for v in (first, second) if len(normalize_phone(v)) >= 7 and "@" not in v]

    with ENGINE.connect() as conn:
        # Customer ID + exact email or exact normalized phone.
        if id_candidates:
            cid = int(id_candidates[0])
            if email_candidates:
                row = conn.execute(text("""
                    SELECT CustomerId FROM Customer
                    WHERE CustomerId = :cid AND LOWER(TRIM(Email)) = LOWER(TRIM(:email))
                """), {"cid": cid, "email": email_candidates[0]}).first()
                if row:
                    with _ATTEMPT_LOCK:
                        _FAILED_ATTEMPTS.pop(attempt_key, None)
                    return int(row[0])
            if phone_candidates:
                expected = normalize_phone(phone_candidates[0])
                rows = conn.execute(text(
                    "SELECT CustomerId, Phone FROM Customer WHERE CustomerId = :cid"
                ), {"cid": cid}).fetchall()
                if rows and rows[0][1] and normalize_phone(rows[0][1]) == expected:
                    with _ATTEMPT_LOCK:
                        _FAILED_ATTEMPTS.pop(attempt_key, None)
                    return cid

        # Exact email + exact phone, without requiring the customer ID.
        if email_candidates and phone_candidates:
            email = email_candidates[0]
            phone = normalize_phone(phone_candidates[0])
            rows = conn.execute(text("""
                SELECT CustomerId, Phone FROM Customer
                WHERE LOWER(TRIM(Email)) = LOWER(TRIM(:email))
            """), {"email": email}).fetchall()
            for cid, db_phone in rows:
                if db_phone and normalize_phone(db_phone) == phone:
                    with _ATTEMPT_LOCK:
                        _FAILED_ATTEMPTS.pop(attempt_key, None)
                    return int(cid)

    with _ATTEMPT_LOCK:
        _FAILED_ATTEMPTS.setdefault(attempt_key, []).append(now)
    return None
