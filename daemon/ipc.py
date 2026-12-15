#!/usr/bin/env python3
import json
import os 
import socket
import sys
import threading
import time
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT_DIR))

from daemon import db
from shared import config 

_io_lock = threading.Lock()

def _read_json(path, default):

    if not path.exists():
        return default

    try:
        with open(path, "r", encoding="utf-8") as file:
            return json.load(file)

    except (json.JSONDecodeError, OSError):
        return default

def _write_json(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8") as file:
        json.dump(data, file, indent=2)

    os.chmod(path, 0o644)

def _get_rules():
    rules = {key: list(val) for key, val in config.EMPTY_RULES.items()}
    saved = _read_json(config.RULES_FILE, {})

    if isinstance(saved, dict):
        for key in rules:
            if isinstance(saved.get(key), list):
                rules[key] = saved[key]

    return rules

def _is_session_active(state):
    return bool(state and state.get("active") and state.get("end_time", 0) > time.time())

def handle_command(request):
    if not isinstance(request, dict):
        return {"ok": False, "error": "Invalid request format."}

    cmd = str(request.get("cmd", "")).strip().lower()

    with _io_lock:
        state = _read_json(config.STATE_FILE, None)
        active = _is_session_active(state)

        if cmd == "status":
            rules = _get_rules()
            if active:
                remaining = max(0, int(state["end_time"] - time.time()))
                return {
                    "ok": True,
                    "active": True,
                    "mode": state.get("mode", config.MODE_EMBER),
                    "remaining_seconds": remaining,
                    "rules": state.get("rules") or rules,
                }
            return {
                "ok": True,
                "active": False,
                "rules": rules,
            }
        if cmd == "start":
            if active:
                return {"ok": False, "error": "A focus session is already active."}

            mode = str(request.get("mode", config.MODE_EMBER)).strip().lower()
            if mode not in config.VALID_MODES:
                return {"ok": False, "error": f"Invalid mode '{mode}'. Choose from: {', '.join(config.VALID_MODES)}"}

            try:
                duration = int(request.get("duration_seconds", config.DEFAULT_DURATION_SECONDS))

            except (TypeError, ValueError):
                return {"ok": False, "error": "Duration must be a valid number."}

            if duration <= 0:
                return {"ok": False, "error": "Duration must be greater than 0."}

            rules = _get_rules()
            now = time.time()
            new_state = {
                "active": True,
                "mode": mode,
                "start_time": now,
                "end_time": now + duration,
                "rules": rules,
            }

            _write_json(config.STATE_FILE, new_state)
            return {
                "ok": True,
                "message": f"Started {mode} session for {duration}s.",
                "state": new_state,
            }

        if cmd == "stop":

            if not active:
                return {"ok": False, "error": "No active focus session to stop."}

            mode = state.get("mode", config.MODE_EMBER)

            if mode != config.MODE_EMBER:
                db.log_temptation("stop_attempt", mode)
                return {
                    "ok": False,
                    "error": f"Blocked! Cannot stop an active '{mode}' session until the timer finishes.",
                }

            db.log_session(
                mode,
                state.get("start_time", time.time()),
                time.time(),
                completed=False
            )

            if config.STATE_FILE.exists():
                config.STATE_FILE.unlink()

            return {
                "ok": True,
                "message": "Ember session stopped.",
            }

        if cmd == "get_rules":
            return {
                "ok": True,
                "rules": _get_rules(),
            }

        if cmd == "stats":
            try:
                days = int(request.get("days", 30))
            except (TypeError, ValueError):
                days = 30
            return {"ok": True, "stats": db.get_stats(days=days)}

        if cmd in ("add_rule", "remove_rule", "clear_rules"):

            if active:
                return {
                    "ok": False,
                    "error": "Locked! Cannot edit rules while a focus session is active.",
                }

            rules = _get_rules()
            category = str(request.get("category", "")).strip()

            if cmd == "clear_rules":

                if category == "all":
                    rules = {key: [] for key in config.EMPTY_RULES}
                    _write_json(config.RULES_FILE, rules)
                    return {
                        "ok": True, 
                        "message": "Cleared all rules lists.",
                        "rules": rules,
                    }
                if category not in rules:
                    return {
                        "ok":False,
                        "error": f"Unknown category '{category}'.",
                        "rules": rules,
                    }

                rules[category] = []
                _write_json(config.RULES_FILE, rules)
                return {
                    "ok": True,
                    "message": f"Cleared '{category}'.",
                    "rules": rules,
                }
            if category not in rules:
                return {
                    "ok": False,
                    "error": f"Unknown category '{category}'."
                }

            value = str(request.get("value", "")).strip().lower()
            if not value:
                return {
                    "ok": False,
                    "error": "Rule value cannot be empty."
                }

            if cmd == "add_rule":
                if value not in rules[category]:
                    rules[category].append(value)
                    rules[category].sort()

                _write_json(config.RULES_FILE, rules)
                return {
                    "ok": True,
                    "message": f"Added '{value}' to {category}.",
                    "rules": rules
                }

            if cmd == "remove_rule":
                if value not in rules[category]:
                    return {
                        "ok": False, 
                        "error": f"'{value}' is not in {category}."
                    }

                rules[category].remove(value)
                _write_json(config.RULES_FILE, rules)
                return {
                    "ok": True,
                    "message": f"Removed '{value}' from {category}.",
                    "rules": rules,
                }
    return {
        "ok": False,
        "error": f"Unknown command '{cmd}'."
    }

def _serve_forever(stop_event):
    config.RUN_DIR.mkdir(parents=True, exist_ok=True)

    if config.SOCKET_PATH.exists():
        config.SOCKET_PATH.unlink()

    server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    server.bind(str(config.SOCKET_PATH))
    os.chmod(config.SOCKET_PATH, 0o666)
    server.listen(5)
    server.settimeout(1.0)
    print(f"[ipc] Listening on {config.SOCKET_PATH}", flush=True)

    try:
        while not stop_event.is_set():
            try:
                conn, _ = server.accept()

            except socket.timeout:
                continue

            except OSError:
                break

            with conn:
                try:
                    reader = conn.makefile("r", encoding="utf-8")
                    raw_line = reader.readline()

                    if not raw_line:
                        continue

                    request = json.loads(raw_line)
                    response = handle_command(request)

                except (json.JSONDecodeError, OSError) as err:
                    response = {
                        "ok": False,
                        "error": f"Bad request: {err}"
                    }

                try:
                    payload = (json.dumps(response) + "\n").encode("utf-8")
                    conn.sendall(payload)

                except OSError:
                    pass
    finally:
        server.close()
        if config.SOCKET_PATH.exists():
            config.SOCKET_PATH.unlink()

        print ("[ipc] Socket closed.", flush=True)

def start_ipc_server():
    stop_event = threading.Event()
    thread = threading.Thread(target=_serve_forever, args=(stop_event,), daemon=True)
    thread.start()
    return stop_event, thread


    