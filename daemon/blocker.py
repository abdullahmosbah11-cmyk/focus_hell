#!/usr/bin/env python3

import json
import os
import signal
import socket
import subprocess
import sys
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT_DIR))

from shared import config

def get_process_name(pid_dir):
    try:
        raw_cmdline = (pid_dir / "cmdline").read_bytes()
        if raw_cmdline:
            first_part = raw_cmdline.split(b"\x00")[0].decode("utf-8", errors="ignore")

            if first_part:
                return Path(first_part).name.lower()

        return (pid_dir / "comm").read_text(encoding="utf-8", errors="ignore").strip().lower()
    except OSError:
        return ""

def enforce_processes(mode, rules):
    killed = []
    my_pid = os.getpid()

    blacklist = [name.strip().lower() for name in rules.get("blacklist_processes", []) if name.strip()]
    whitelist = {name.strip().lower() for name in rules.get("whitelist_processes", []) if name.strip()}
    protected = {name.lower() for name in config.SYSTEM_PROTECTED_PROCESSES}

    for pid_dir in Path("/proc").iterdir():
        if not pid_dir.name.isdigit():
            continue

        pid = int(pid_dir.name)
        if pid == my_pid:
            continue

        try:
            uid = pid_dir.stat().st_uid

        except OSError:
            continue

        if uid < 1000:
            continue

        proc_name = get_process_name(pid_dir)
        if not proc_name or proc_name in protected:
            continue

        should_kill = False
        if mode in (config.MODE_EMBER, config.MODE_INFERNO):
            if any(blocked in proc_name for blocked in blacklist):
                should_kill = True

        elif mode == config.MODE_ABYSS:
            if proc_name not in whitelist:
                should_kill = True

        if should_kill:
            try:
                os.kill(pid, signal.SIGKILL)
                killed.append(proc_name)
                print(f"[blocker] killed process: {proc_name} (PID {pid})", flush=True)

            except OSError:
                pass

    return killed

def get_hyprland_env():
    runtime_root = Path("/run/user")
    if not runtime_root.exists():
        return None

    for user_dir in runtime_root.iterdir():
        hypr_dir = user_dir / "hypr"
        if not hypr_dir.is_dir():
            continue

        for instance_dir in hypr_dir.iterdir():
            if (instance_dir / ".socket.sock").exists():
                env = os.environ.copy()
                env["XDG_RUNTIME_DIR"] = str(user_dir)
                env["HYPRLAND_INSTANCE_SIGNATURE"] = instance_dir.name
                return env

    return None

def enforce_hyprland_windows(mode, rules):
    closed = []
    hypr_env = get_hyprland_env()
    if not hypr_env:
        return closed

    try: 
        result = subprocess.run(
        ["hyprctl", "clients", "-j"],
        capture_output=True,
        text=True,
        env=hypr_env,
        timeout=2,)
        
        if result.returncode != 0 or not result.stdout.strip():
            return closed

        clients = json.loads(result.stdout)

    except (subprocess.SubprocessError, json.JSONDecodeError, OSError):
        return closed

    keywords = [kw.strip().lower() for kw in rules.get("blacklist_window_keywords", []) if kw.strip()]
    whitelist = {name.strip().lower() for name in rules.get("whitelist_processes", []) if name.strip()}

    for window in clients:
        address = window.get("address", "")
        win_class = window.get("class", "").lower()
        win_title = window.get("title", "").lower()

        if not address:
            continue

        should_close = False

        if mode in (config.MODE_EMBER, config.MODE_INFERNO):

            if any(kw in win_class or kw in win_title for kw in keywords):
                should_close = True

        elif mode == config.MODE_ABYSS:
            if not any(allowed in win_class for allowed in whitelist):
                should_close = True

        if should_close:

            try:
                subprocess.run(
                    ["hyprctl", "dispatch", "closewindow", f"address:{address}"],
                    capture_output=True,
                    env=hypr_env,
                    timeout=2,

                )

                closed.append(win_class or win_title)
                print(f"[blocker] Closed window: {win_class} ({win_title})", flush=True)

            except (subprocess.SubprocessError, OSError):
                pass
    return closed            
        
def _set_hosts_immutable(locked):
    flag = "+i" if locked else "-i"

    try:
        subprocess.run(
            ["chattr", flag, str(config.HOSTS_FILE)],
            capture_output=True,
            timeout=2
        )

    except (subprocess.SubprocessError, OSError):
        pass

def _strip_hosts_block(content):
    lines = content.splitlines()
    cleaned = []
    inside_block = False

    for line in lines:
        if line.strip() == config.HOSTS_MARKER_START:
            inside_block = True
            continue

        if line.strip() == config.HOSTS_MARKER_END:
            inside_block = False
            continue

        if not inside_block:
            cleaned.append(line)

    return "\n".join(cleaned).rstrip() + "\n"

def apply_hosts_block(domains):
    clean_domains = sorted({d.strip().lower() for d in domains if d.strip()})
    if not clean_domains:
        return

    _set_hosts_immutable(False)
    try:
        current = config.HOSTS_FILE.read_text(encoding="utf-8") if config.HOSTS_FILE.exists() else ""
        base_text = _strip_hosts_block(current)

        block_lines = [config.HOSTS_MARKER_START]

        for domain in clean_domains:
            block_lines.append(f"0.0.0.0 {domain}")
            block_lines.append(f":: {domain}")

        block_lines.append(config.HOSTS_MARKER_END)

        new_text = base_text + "\n" + "\n".join(block_lines)+ "\n"
        config.HOSTS_FILE.write_text(new_text, encoding="utf-8")
        _set_hosts_immutable(True)
        print(f"[blocker] Blocked {len(clean_domains)} domains in /etc/hosts", flush=True)

    except OSError as err:
        print(f"[blocker] Failed updating /etc/hosts: {err}", flush=True)

def clear_hosts_block():
    _set_hosts_immutable(False)
    try:
        if not config.HOSTS_FILE.exists():
            return

        current = config.HOSTS_FILE.read_text(encoding="utf-8")
        base_text = _strip_hosts_block(current)
        config.HOSTS_FILE.write_text(base_text, encoding="utf-8")

    except OSError as err:
        print(f"[blocker] Failed clearing /etc/hosts: {err}", flush=True)

def _resolve_domain_ips(domains):
    ipv4 = set()
    ipv6 = set()
    ignored = {"0.0.0.0", "::", "127.0.0.1", "::1"}

    for domain in domains:
        clean = domain.strip().lower()
        if not clean:
            continue

        try:
            infos = socket.getaddrinfo(clean, None)
            for family, _, _, _, sockaddr in infos:
                ip = sockaddr[0]

                if ip in ignored:
                    continue

                if family == socket.AF_INET:
                    ipv4.add(ip)

                elif family == socket.AF_INET6:
                    ipv6.add(ip)

        except OSError:
            continue

    return sorted(ipv4), sorted(ipv6)

def clear_firewall_rules():
    try:
        subprocess.run(
            ["nft", "delete", "table", "inet", config.NFT_TABLE_NAME],
            capture_output=True,
            timeout=2,
        )

    except (subprocess.SubprocessError, OSError):
        pass

def apply_firewall_rules(mode, rules):
    clear_firewall_rules()
    nft_rules = []

    if mode in (config.MODE_EMBER, config.MODE_INFERNO):
        domains = rules.get("blacklist_domains", [])
        ipv4_list, ipv6_list = _resolve_domain_ips(domains)

        if ipv4_list:
            nft_rules.append(f"        ip daddr {{ {', '.join(ipv4_list)} }} drop")

        if ipv6_list:
            nft_rules.append(f"        ip6 daddr {{ {', '.join(ipv6_list)} }} drop")

    elif mode == config.MODE_ABYSS:
        nft_rules.append('        oifname != "lo" drop')

    if not nft_rules:
        return

    rules_body = "\n".join(nft_rules)
    nft_scripts = (
        f"table inet {config.NFT_TABLE_NAME} {{\n"
        f"    chain output {{\n"
        f"        type filter hook output priority 0; policy accept;\n"
        f"{rules_body}\n"
        f"    }}\n"
        f"}}\n"
    )

    try:
        result = subprocess.run(
            ["nft", "-f", "-"],
            input=nft_scripts,
            capture_output=True,
            text=True,
            timeout=3
        )

        if result.returncode == 0:
            print(f"[blocker] nftables rules active ({mode})", flush=True)

        else:
            print(f"[blocker] nftables error: {result.stderr.strip()}", flush=True)
    except (subprocess.SubprocessError, OSError) as err:
        print(f"[blocker] Failed running nft: {err}", flush=True)

def activate_network_blocks(mode, rules):
    apply_firewall_rules(mode, rules)

    if mode in (config.MODE_EMBER, config.MODE_INFERNO):
        apply_hosts_block(rules.get("blacklist_domains", []))

def enforce_tick(mode, rules):
    killed = enforce_processes(mode, rules)
    closed = enforce_hyprland_windows(mode, rules)

    return {
        "killed_processes": killed,
        "closed_windows": closed,
    }

def deactivate_all_blocks():
    clear_hosts_block()
    clear_firewall_rules()
    print("[blocker] All network blocks cleared.", flush=True)