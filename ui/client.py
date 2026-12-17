#!/usr/bin/env python3

import json
import socket
import sys
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT_DIR))

from shared import config

class FocusClient:

    def __init__(self, socket_path=config.SOCKET_PATH, timeout=2.0):
        self.socket_path = Path(socket_path)
        self.timeout = timeout

    def send(self, payload):
        if not self.socket_path.exists():
            return {"ok": False, "error": "Daemon offline (socket missing)."}

        try:
            with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as client:
                client.settimeout(self.timeout)
                client.connect(str(self.socket_path))

                raw_request = (json.dumps(payload) + "\n").encode("utf-8")
                client.sendall(raw_request)

                reader = client.makefile("r", encoding="utf-8")
                raw_line = reader.readline()

                if not raw_line:
                    return {"ok": False, "error": "Empty response from daemon."}
                
                return json.loads(raw_line) 
        except (OSError, json.JSONDecodeError) as err:
            return {"ok": False, "error": f"IPC error: {err}"}

    def get_status(self):
        return self.send({"cmd": "status"})

    def start_session(self, mode, duration_seconds):
        return self.send({
            "cmd": "start",
            "mode": mode,
            "duration_seconds": int(duration_seconds),
        })

    def stop_session(self):
        return self.send({"cmd": "stop"})

    def get_rules(self):
        return self.send({"cmd": "get_rules"})

    def add_rule(self, category, value):
        return self.send({
            "cmd": "add_rule",
            "category": category,
            "value": value,
        })

    def remove_rule(self, category, value):
        return self.send({
            "cmd": "remove_rule",
            "category": category,
            "value": value,
        })

    def clear_rules(self, category="all"):
        return self.send({
            "cmd": "clear_rules",
            "category": category,        
        })

    def get_stats(self, days=30):
        return self.send({"cmd": "stats", "days": int(days)})