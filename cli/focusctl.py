#!/usr/bin/env python3

import argparse
import json
import socket
import sys
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT_DIR))

from shared import config

CATEGORY_MAP = {
    "app": "blacklist_processes",
    "proc": "blacklist_processes",
    "blacklist_processes": "blacklist_processes",
    "window": "blacklist_window_keywords",
    "win": "blacklist_window_keywords",
    "blacklist_window_keywords": "blacklist_window_keywords",
    "domain": "blacklist_domains",
    "web": "blacklist_domains",
    "blacklist_domains": "blacklist_domains",
    "allow": "whitelist_processes",
    "whitelist": "whitelist_processes",
    "whitelist_processes": "whitelist_processes",
}

def send_request(payload):

    if not config.SOCKET_PATH.exists():
        print("[focusctl] Error: focus-hell daemon is not running (socket missing).")
        sys.exit(1)

    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as client:
            client.settimeout(5.0)
            client.connect(str(config.SOCKET_PATH))
            client.sendall((json.dumps(payload) + "\n").encode('utf-8'))
            reader = client.makefile("r", encoding="utf-8")
            raw_line = reader.readline()

            if not raw_line:
                print("[focusctl] Error: Empty response from daemon.")
                sys.exit(1)

            return json.loads(raw_line)

    except (OSError, json.JSONDecodeError) as err:
        print(f"[focusctl] Connection error: {err}")
        sys.exit(1)

def format_seconds(total_seconds):
    hours, rem = divmod(max(0, int(total_seconds)), 3600)
    minutes, seconds = divmod(rem, 60)

    if hours > 0:
        return f"{hours:02d}:{minutes:02d}:{seconds:02d}"
    return f"{minutes:02d}:{seconds:02d}"

def parse_duration(text):
    raw = text.strip().lower()

    if raw.endswith("s"):
        return int(raw[:-1])

    if raw.endswith("m"):
        return int(raw[:-1]) * 60

    if raw.endswith("h"):
        return int(raw[:-1]) * 3600

    return int(raw) * 60

def print_rules(rules):
    labels = (
        ("blacklist_processes", "Blocked Apps (app)"),
        ("blacklist_window_keywords", "Blocked Windows (window)"),
        ("blacklist_domains", "Blocked Domains (domain)"),
        ("whitelist_processes", "Abyss Whitelist (allow)"),
    )    

    for key, label in labels:
        items = rules.get(key, [])
        display = ", ".join(items) if items else "(empty)"
        print(f"  {label}: {display}")

def resolve_category(name, allow_all=False):
    key = name.strip().lower()
    if allow_all and key == "all":
        return "all"

    mapped = CATEGORY_MAP.get(key)

    if not mapped:
        valid = "app, window, domain, allow" + (", all" if allow_all else"")
        print(f"[focusctl] Unknown category '{name}'. Use one of: {valid}")
        sys.exit(1)
    return mapped

def build_parser():
    parser = argparse.ArgumentParser(
        prog="focusctl",
        description="Control the Focus Hell root enforcement daemon.",
    )       

    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("status", help="Show current session status and rules.")

    stats_cmd = sub.add_parser("stats", help="Show focus stats, streaks, and temptations.")
    stats_cmd.add_argument(
        "--days",
        type=int,
        default=30,
        help="Number of days to include in heatmap stats (default: 30).",
    )

    start_cmd = sub.add_parser("start", help="Start a focus session.")
    start_cmd.add_argument("mode", choices=config.VALID_MODES, help="Focus strictness mode.")
    start_cmd.add_argument(
        "duration",
        nargs="?",
        default="25m",
        help="Duration (e.g. 25, 25m, 45s, 1h). Defaults to 25m.",
    )

    sub.add_parser("stop", help="Stop an active Ember session.")

    rules_cmd = sub.add_parser("rules", help="View or edit your focus rules.")
    rules_sub = rules_cmd.add_subparsers(dest="action", required=True)

    rules_sub.add_parser("list", help="List all configured rules.")

    add_cmd = rules_sub.add_parser("add", help="Add an item to a rule list.")
    add_cmd.add_argument("category", help="Category: app, window, domain, or allow.")
    add_cmd.add_argument("value", help="App name, keyword, or domain to add.")

    rm_cmd = rules_sub.add_parser("remove", help="Remove an item from a rule list.")
    rm_cmd.add_argument("category", help="Category: app, window, domain, or allow.")
    rm_cmd.add_argument("value", help="App name, keyword, or domain to remove.")

    clear_cmd = rules_sub.add_parser("clear", help="Clear a rule list or all lists.")
    clear_cmd.add_argument("category", help="Category: app, window, domain, allow, or all.")

    return parser

def main():
    parser = build_parser()
    args = parser.parse_args()

    if args.command == "rules":
        if args.action == "list":

            res = send_request({"cmd": "get_rules"})
            if not res.get("ok"):
                print(f"[focusctl] Error: {res.get('error')}")
                sys.exit(1)

            print("Rules:")
            print_rules(res.get("rules", {}))
            return

        if args.action == "clear":
            category = resolve_category(args.category, allow_all=True)
            res = send_request({"cmd": "clear_rules", "category": category})

        elif args.action == "add":
            category = resolve_category(args.category)
            res = send_request({"cmd": "add_rule", "category": category, "value": args.value})

        elif args.action == "remove":
            category = resolve_category(args.category)
            res = send_request({"cmd": "remove_rule", "category": category, "value": args.value})

        else:
            sys.exit(1)

        if res.get("ok"):
            print(res.get("message"))
        else:
            print(f"[focusctl] Error: {res.get('error')}")
            sys.exit(1)
        return

    if args.command == "status":

        res = send_request({"cmd": "status"})

        if not res.get("ok"):
            print(f"[focusctl] Error: {res.get('error')}")
            sys.exit(1)

        if res.get("active"):
            mode = res.get("mode", "unknown").upper()
            time_left = format_seconds(res.get("remaining_seconds", 0))
            print(f"Status: ACTIVE ({mode}) | Time left: {time_left}")

        else:
            print("Status: IDLE (no active session)")

        print("Rules:")
        print_rules(res.get("rules", {}))
        return

    if args.command == "start":
        try: 
            duration_seconds = parse_duration(args.duration)

        except ValueError:
            print(f"[focusctl] Invalid duration '{args.duration}'. Examples: 25, 25m, 45s, 1h")
            sys.exit(1)

        res = send_request({
            "cmd": "start",
            "mode": args.mode,
            "duration_seconds": duration_seconds,
        })

        if res.get("ok"):
            print(res.get("message"))

        else:
            print(f"[focusctl] Error: {res.get('error')}")
            sys.exit(1)

        return

    if args.command == "stop":
        res = send_request({"cmd": "stop"})

        if res.get("ok"):
            print(res.get("message"))

        else:
            print(f"[focusctl] Error: {res.get('error')}")
            sys.exit(1)
        return

    if args.command == "stats":
        res = send_request({"cmd": "stats", "days": args.days})
        if not res.get("ok"):
            print(f"[focusctl] Error: {res.get('error')}")
            sys.exit(1)

        stats = res.get("stats", {})
        print("Focus Stats:")
        print(f"  Today : {format_seconds(stats.get('today_seconds', 0))}")
        print(f"  Week  : {format_seconds(stats.get('week_seconds', 0))}")
        print(f"  Total : {format_seconds(stats.get('total_seconds', 0))}")
        print( 
            f"  Sessions : {stats.get('completed_sessions', 0)} completed, "
            f"{stats.get('failed_sessions', 0)} stopped early"
        )
        print(
            f"  Streaks  : {stats.get('current_streak', 0)}d current "
            f"(longest: {stats.get('longest_streak', 0)}d)"
        )
        print(f"  Temptations blocked: {stats.get('temptations_total', 0)}")

        top = stats.get("top_temptations", [])
        if top:
            print("  Top distractions:")
            for item in top:
                print(f"    - {item['target']}: {item['count']}x")

        return
    
if __name__ == "__main__":
    main()
