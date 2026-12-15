#!/usr/bin/env python3

import os 
import sqlite3 
import sys
import threading
import time
from datetime import date, datetime, timedelta
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT_DIR))

from shared import config
_db_lock = threading.Lock()

def _connect():
    config.DATA_DIR.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(config.DB_FILE), timeout=5.0)
    conn.row_factory = sqlite3.Row
    return conn

def init_db():
    with _db_lock:
        conn = _connect()
        try:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS sessions (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    mode TEXT NOT NULL,
                    started_at REAL NOT NULL,
                    ended_at REAL NOT NULL,
                    duration_seconds INTEGER NOT NULL,
                    completed INTEGER NOT NULL
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS temptations (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    timestamp REAL NOT NULL,
                    kind TEXT NOT NULL,
                    target TEXT NOT NULL
                )
                """
            )

            conn.commit()

        finally:
            conn.close()

        if config.DB_FILE.exists():
            os.chmod(config.DB_FILE, 0o644)

def log_session(mode, started_at, ended_at, completed=True):
    duration = max(0, int(ended_at - started_at))
    with _db_lock:
        conn = _connect()
        try: 
            conn.execute(
                """ 
                INSERT INTO sessions (mode, started_at, ended_at, duration_seconds, completed)
                VALUES (?, ?, ?, ?, ?)
                """, 
                (mode, float(started_at), float(ended_at), duration, 1 if completed else 0),
            )
            conn.commit()
        finally:
            conn.close()

def log_temptation(kind, target):
    clean_target = str(target).strip().lower()

    if not clean_target:
        return

    with _db_lock:
        conn = _connect()
        try:
            conn.execute(
                "INSERT INTO temptations (timestamp, kind, target) VALUES (?, ?, ?)",
                (time.time(), str(kind).strip().lower(), clean_target),
            )
            conn.commit()

        finally:
            conn.close()

def _calculate_streaks(sorted_days):
    if not sorted_days:
        return 0, 0

    longest = 1
    run = 1
    for i in range(1, len(sorted_days)):
        if (sorted_days[i] - sorted_days[i - 1]).days == 1:
            run += 1
            if run > longest:
                longest = run
        else:
            run = 1

    today = date.today()
    yesterday = today - timedelta(days=1)

    if sorted_days[-1] not in (today, yesterday):
        return 0, longest

    current = 1 
    for i in range(len(sorted_days) - 1, 0, -1):
        if (sorted_days[i] - sorted_days[i - 1]).days == 1:
            current += 1

        else:
            break
    return current, longest

def get_stats(days=30):
    today = date.today()
    week_cutoff = today - timedelta(days=6)
    heatmap_cutoff = today - timedelta(days=max(1, days) - 1)

    with _db_lock:
        conn = _connect()
        try:
            session_rows = conn.execute(
                "SELECT started_at, duration_seconds, completed FROM sessions"
            ).fetchall()

            temptations_total = conn.execute(
                "SELECT COUNT(*) FROM temptations"
            ).fetchone()[0]

            top_rows = conn.execute(
                """
                SELECT target, COUNT(*) AS hits
                FROM temptations
                GROUP BY target
                ORDER BY hits DESC
                LIMIT 5
                """
            ).fetchall()
        finally:
            conn.close()

    today_seconds = 0
    week_seconds = 0
    total_seconds = 0
    completed_sessions = 0
    failed_sessions = 0
    completed_days = set()
    heatmap = {}

    for row in session_rows:
        if row ["completed"]:
            completed_sessions += 1
            dur = row["duration_seconds"]
            total_seconds += dur

            session_day = datetime.fromtimestamp(row["started_at"]).date()
            completed_days.add(session_day)

            if session_day == today:
                today_seconds += dur

            if session_day >= week_cutoff:
                week_seconds += dur

            if session_day >= heatmap_cutoff:
                day_key = session_day.isoformat()
                heatmap[day_key] = heatmap.get(day_key, 0) + dur

        else:
            failed_sessions += 1

    current_streak, longest_streak = _calculate_streaks(sorted(completed_days))
    
    return {
        "today_seconds": today_seconds,
        "week_seconds": week_seconds,
        "total_seconds": total_seconds,
        "completed_sessions": completed_sessions,
        "failed_sessions": failed_sessions,
        "current_streak": current_streak,
        "longest_streak": longest_streak,
        "temptations_total": temptations_total,
        "top_temptations": [
            {"target": row["target"], "count": row["hits"]} for row in top_rows
        ],
        "heatmap": heatmap,
    }
