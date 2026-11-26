#!/usr/bin/env python3
"""
Thin Zalo Bot API CLI helper (env-configured, IPv4-safe).

Requires:
  export ZALO_BOT_TOKEN="<bot_id>:<secret>"
"""

import json
import os
import socket
import sys
import urllib.error
import urllib.request

# Force IPv4 on hosts where IPv6 is blackholed
_orig_getaddrinfo = socket.getaddrinfo
socket.getaddrinfo = lambda h, p, f=0, t=0, pr=0, fl=0: _orig_getaddrinfo(h, p, socket.AF_INET, t, pr, fl)


def get_base_url() -> str:
    token = os.getenv("ZALO_BOT_TOKEN", "").strip()
    if not token:
        sys.exit("ERROR: ZALO_BOT_TOKEN environment variable is not set.")
    return f"https://bot-api.zaloplatforms.com/bot{token}"


def call_api(method: str, payload: dict | None = None) -> dict:
    url = f"{get_base_url()}/{method}"
    data = json.dumps(payload).encode("utf-8") if payload else None
    headers = {"Content-Type": "application/json"}
    req = urllib.request.Request(url, data=data, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=35) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        err_body = e.read().decode("utf-8", "replace")
        return {"ok": False, "http_status": e.code, "error": err_body}
    except Exception as e:
        return {"ok": False, "error": str(e)}


def get_me() -> dict:
    return call_api("getMe")


def get_updates(timeout: int = 20) -> dict:
    return call_api("getUpdates", {"timeout": str(timeout)})


def send_message(chat_id: str, text: str, parse_mode: str = "markdown") -> dict:
    return call_api(
        "sendMessage",
        {
            "chat_id": chat_id,
            "text": text,
            "parse_mode": parse_mode,
        },
    )


if __name__ == "__main__":
    if len(sys.argv) < 2:
        print("Usage: zalo_bot.py [me|updates [timeout]|send <chat_id> <text>]")
        sys.exit(1)
    cmd = sys.argv[1]
    if cmd == "me":
        print(json.dumps(get_me(), indent=2, ensure_ascii=False))
    elif cmd == "updates":
        t = int(sys.argv[2]) if len(sys.argv) > 2 else 5
        print(json.dumps(get_updates(timeout=t), indent=2, ensure_ascii=False))
    elif cmd == "send":
        if len(sys.argv) < 4:
            print("Usage: zalo_bot.py send <chat_id> <text>")
            sys.exit(1)
        cid = sys.argv[2]
        msg = " ".join(sys.argv[3:])
        print(json.dumps(send_message(cid, msg), indent=2, ensure_ascii=False))
    else:
        print("Usage: zalo_bot.py [me|updates [timeout]|send <chat_id> <text>]")
        sys.exit(1)
