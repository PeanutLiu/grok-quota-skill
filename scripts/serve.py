#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Answer "how much Grok quota is left" over HTTP, so a bot can just ask.

    GET /quota            -> 额度：已耗尽（personal-team-blocked:spending-limit）
    GET /quota?format=json-> {"status": "exhausted", "text": "额度：已耗尽", ...}
    GET /health           -> {"ok": true}

The probe logic lives in quota.py and is reused here. Results are cached for
--ttl seconds (default 60) so a chatty bot cannot burn tokens.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import threading
import time
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import parse_qs, urlparse

# pythonw.exe (the only way to run windowless) gives sys.stdout = None.
if sys.stdout is None:
    sys.stdout = open(os.devnull, "w")
if sys.stderr is None:
    sys.stderr = open(os.devnull, "w")

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import quota  # noqa: E402

STATUS_FILE = HERE.parent / "quota-status.txt"
CACHE = {"ts": 0.0, "verdict": None}
LOCK = threading.Lock()
LOG_PATH = ""


def log(line: str) -> None:
    stamp = time.strftime("%Y-%m-%d %H:%M:%S")
    text = f"{stamp} {line}"
    if LOG_PATH:
        try:
            with open(LOG_PATH, "a", encoding="utf-8") as fh:
                fh.write(text + "\n")
        except OSError:
            pass
    if sys.stdout:
        try:
            sys.stdout.write(text + "\n")
            sys.stdout.flush()
        except Exception:
            pass


def render_text(verdict: dict) -> str:
    label = quota.VERDICTS.get(verdict.get("status"), quota.VERDICTS["unknown"])[0]
    code = verdict.get("code") or ""
    return f"{label}（{code}）" if code else label


def current_verdict(ttl: float, args) -> dict:
    now = time.time()
    with LOCK:
        if CACHE["verdict"] is not None and now - CACHE["ts"] < ttl:
            return CACHE["verdict"]
        verdict = quota.run(args)
        CACHE["ts"] = time.time()
        CACHE["verdict"] = verdict
        try:
            STATUS_FILE.write_text(render_text(verdict) + "\n", encoding="utf-8")
        except OSError:
            pass
        return verdict


class QuotaServer(ThreadingHTTPServer):
    # On Windows SO_REUSEADDR lets a second process bind the same port silently.
    allow_reuse_address = os.name != "nt"


class Handler(BaseHTTPRequestHandler):
    server_version = "grok-quota"
    token = ""
    ttl = 60.0
    probe_args = None

    def log_message(self, fmt, *args):  # keep the console readable
        log("%s %s" % (self.address_string(), fmt % args))

    def _send(self, code: int, body: bytes, ctype: str) -> None:
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _authorized(self, query: dict) -> bool:
        if not self.token:
            return True
        supplied = (query.get("token") or [""])[0] or self.headers.get("X-Token", "")
        return supplied == self.token

    def do_GET(self):
        parsed = urlparse(self.path)
        route = parsed.path.rstrip("/") or "/"
        query = parse_qs(parsed.query)
        if not self._authorized(query):
            self._send(401, b'{"error":"unauthorized"}', "application/json; charset=utf-8")
            return
        if route == "/health":
            self._send(200, b'{"ok":true}', "application/json; charset=utf-8")
            return
        if route == "/quota":
            verdict = current_verdict(self.ttl, self.probe_args)
            if (query.get("format") or [""])[0] == "json":
                payload = dict(verdict)
                payload["text"] = render_text(verdict)
                payload["cached_ttl"] = self.ttl
                body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
                self._send(200, body, "application/json; charset=utf-8")
            else:
                self._send(200, (render_text(verdict) + "\n").encode("utf-8"), "text/plain; charset=utf-8")
            return
        hint = "GET /quota  |  GET /quota?format=json  |  GET /health\n"
        self._send(200, hint.encode("utf-8"), "text/plain; charset=utf-8")


def _already_running(port: int) -> bool:
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/health", timeout=2) as resp:
            return resp.status == 200
    except Exception:
        return False


def parse_args():
    p = argparse.ArgumentParser(description="Serve Grok quota over HTTP.")
    p.add_argument("--host", default="127.0.0.1")
    p.add_argument("--port", type=int, default=8787)
    p.add_argument("--ttl", type=float, default=60.0, help="cache seconds")
    p.add_argument("--token", default="", help="required when binding to a non-loopback host")
    p.add_argument("--log", default="", help="append log lines to this file")
    p.add_argument("--auth-file", default=None)
    p.add_argument("--model", default=None)
    p.add_argument("--base", default=None)
    p.add_argument("--timeout", type=float, default=12.0)
    p.add_argument("--retries", type=int, default=3, help="transport retries per probe")
    return p.parse_args()


def main() -> int:
    global LOG_PATH
    args = parse_args()

    if args.log:
        LOG_PATH = os.path.abspath(args.log)
        Path(LOG_PATH).parent.mkdir(parents=True, exist_ok=True)
        try:
            if os.path.getsize(LOG_PATH) > 2 * 1024 * 1024:
                open(LOG_PATH, "w", encoding="utf-8").close()
        except OSError:
            pass

    if args.host not in ("127.0.0.1", "localhost", "::1") and not args.token:
        log("refusing to start: non-loopback host requires --token")
        return 1

    Handler.token = args.token
    Handler.ttl = max(0.0, args.ttl)
    Handler.probe_args = SimpleNamespace(
        auth_file=args.auth_file, model=args.model, base=args.base,
        timeout=args.timeout, retries=args.retries,
    )

    try:
        server = QuotaServer((args.host, args.port), Handler)
    except OSError as exc:
        if _already_running(args.port):
            log(f"port {args.port} already served by another instance, exiting quietly")
            return 0
        log(f"cannot bind {args.host}:{args.port}: {exc}")
        return 2
    log(f"listening on http://{args.host}:{args.port}/quota (ttl={Handler.ttl:g}s pid={os.getpid()})")

    def warm():
        try:
            current_verdict(Handler.ttl, Handler.probe_args)
        except Exception as exc:
            log(f"warm-up failed: {type(exc).__name__}")

    threading.Thread(target=warm, daemon=True).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        log("stopped by keyboard")
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
