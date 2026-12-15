#!/usr/bin/env python3

import json
import signal
import sys
import time
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT_DIR))

from daemon import blocker, ipc, db
from shared import config

running = True

def handle_stop(signum, frame):
    global running
    print(f"[focusd] Received signal {signum}, shutting down...", flush=True)
    running = False

def ensure_directories():
    config.DATA_DIR.mkdir(parents=True, exist_ok=True)
    config.RUN_DIR.mkdir(parents=True, exist_ok=True)

def save_state(state):
    with open(config.STATE_FILE, "w", encoding="utf-8") as file:
        json.dump(state, file, indent=2)

def load_state():
    if not config.STATE_FILE.exists():
        return None
    try:
        with open(config.STATE_FILE, "r", encoding="utf-8") as file:
            return json.load(file)

    except (json.JSONDecodeError, OSError):
        return None

def clear_state():
    if config.STATE_FILE.exists():
        config.STATE_FILE.unlink()

def load_rules():
    rules = {key: list(val) for key, val in config.EMPTY_RULES.items()}

    if not config.RULES_FILE.exists():
        return rules

    try:
        with open(config.RULES_FILE, "r", encoding="utf-8") as file:
            saved = json.load(file)

        if isinstance(saved, dict):
            for key in rules:

                if isinstance(saved.get(key), list):
                    rules[key] = saved[key]

    except (json.JSONDecodeError, OSError):
        pass

    return rules

def start_test_session(duration_seconds=300):
    state = {
        "active": True,
        "mode": config.MODE_INFERNO,
        "end_time": time.time() + duration_seconds,
        "rules": load_rules(),
    }    
    save_state(state)
    print(f"[focusd] Test session started ({duration_seconds}s).", flush=True)

def run_daemon():
    signal.signal(signal.SIGTERM, handle_stop)
    signal.signal(signal.SIGINT, handle_stop)

    ensure_directories()
    db.init_db()

    print("[focusd] Daemon started.", flush=True)
    ipc_stop_event, ipc_thread= ipc.start_ipc_server()

    network_active = False

    initial_state = load_state()

    if not (initial_state and initial_state.get("active")):
        blocker.deactivate_all_blocks()
    try:
        while running:
            state = load_state()

            if state and state.get("active"):
                remaining = int(state["end_time"] - time.time())

                if remaining <= 0:
                    print("[focusd] Session complete! Clearing lock.", flush=True)

                    db.log_session(
                        state.get("mode", config.MODE_EMBER),
                        state.get("start_time", time.time()),
                        time.time(),
                        completed=True,
                    )
                   
                    blocker.deactivate_all_blocks()
                    network_active = False
                    clear_state()

                else:
                    mode = state.get("mode", config.MODE_EMBER)
                    rules = state.get("rules") or load_rules()

                    if not network_active:
                        blocker.activate_network_blocks(mode, rules)
                        network_active = True

                    print(f"[focusd] Active ({mode}) | {remaining}s left", flush=True)
                    tick = blocker.enforce_tick(mode, rules)
                    for proc in tick.get("killed_processes", []):
                        db.log_temptation("process", proc)
                    for win in tick.get("closed_windows", []):
                        db.log_temptation("window", win)

            elif network_active:
                blocker.deactivate_all_blocks()
                network_active = False

            time.sleep(config.TICK_INTERVAL_SECONDS)
    finally:
        ipc_stop_event.set()
        ipc_thread.join(timeout=2)

    print("[focusd] Daemon stopped cleanly.", flush=True)

if __name__ == "__main__":
    if "--test" in sys.argv:
        ensure_directories()
        start_test_session()
    run_daemon()