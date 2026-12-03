#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""grok-quota: report remaining Grok quota in one line.

How it works: sends a 1-token minimal request to the same model endpoint the
Grok client uses, then maps the HTTP status to a verdict.
    200 -> quota available
    402 -> out of credits / spending limit reached
    429 -> rate limited
    401/403 -> credential invalid
No grok CLI is invoked. No secret is ever printed.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

CLI_BASE = "https://cli-chat-proxy.grok.com/v1"
API_BASE = "https://api.x.ai/v1"
VERSION = "1.0.1"
MIN_CLIENT_VERSION = "1.0.13"
FALLBACK_MODEL = "grok-4.7"

VERDICTS = {
    "ok": ("额度：可用", 0),
    "exhausted": ("额度：已耗尽", 2),
    "rate_limited": ("额度：限流中", 4),
    "auth": ("额度：凭证失效", 3),
    "expired": ("额度：凭证过期", 3),
    "no_credential": ("额度：凭证缺失", 3),
    "unreachable": ("额度：网络不通", 5),
    "unknown": ("额度：无法判断", 5),
}

CREDIT_HINTS = ("credit", "spending", "quota", "payment required", "insufficient")


def out(text: str, stream=None) -> None:
    stream = stream or sys.stdout
    try:
        stream.reconfigure(encoding="utf-8")  # type: ignore[attr-defined]
    except Exception:
        pass
    stream.write(text + "\n")


# ---------------------------------------------------------------- credentials


def _iter_records(node):
    if isinstance(node, dict):
        if isinstance(node.get("key"), str):
            yield node
        for value in node.values():
            yield from _iter_records(value)


def _parse_ts(value):
    if not isinstance(value, str) or not value:
        return None
    # Python 3.8-3.10 only accept 3 or 6 fractional digits; RFC3339 here can carry 9.
    value = re.sub(r"(\.\d{6})\d+", r"\1", value.strip())
    if value.endswith("Z"):
        value = value[:-1] + "+00:00"
    try:
        return datetime.fromisoformat(value)
    except ValueError:
        return None


def load_credential(auth_file: Path):
    """Return (token, expires_at, source). Token may be None."""
    env_token = (os.environ.get("GROK_TOKEN") or "").strip()
    if env_token:
        return env_token, None, "env:GROK_TOKEN"
    if not auth_file.exists():
        return None, None, f"missing:{auth_file}"
    try:
        data = json.loads(auth_file.read_text(encoding="utf-8"))
    except Exception:
        return None, None, f"unreadable:{auth_file}"
    records = [r for r in _iter_records(data) if r.get("key")]
    if not records:
        return None, None, f"empty:{auth_file}"
    records.sort(key=lambda r: str(r.get("create_time", "")), reverse=True)
    record = records[0]
    return record["key"].strip(), _parse_ts(record.get("expires_at")), f"file:{auth_file.name}"


def token_expired(expires_at) -> bool:
    if expires_at is None:
        return False
    now = datetime.now(timezone.utc)
    if expires_at.tzinfo is None:
        expires_at = expires_at.replace(tzinfo=timezone.utc)
    return expires_at <= now


# ---------------------------------------------------------------------- http


def request(url: str, token: str, payload=None, timeout: float = 12.0, versioned: bool = True,
            attempts: int = 3):
    """Return (status, body_text). status is None on transport failure.

    A 1-token probe over a long-lived connection gets reset now and then; one
    reset must not turn a real answer into "network down", so transport
    failures are retried a few times before giving up.
    """
    tries = max(1, attempts)
    for i in range(tries):
        status, body = _request_once(url, token, payload, timeout, versioned)
        if status is not None or i == tries - 1:
            return status, body
        time.sleep(0.4 * (2 ** i))


def _request_once(url: str, token: str, payload=None, timeout: float = 12.0, versioned: bool = True):
    headers = {
        "Authorization": "Bearer " + token,
        "Accept": "application/json",
        "User-Agent": f"grok-quota/{VERSION}",
    }
    if versioned:
        headers["x-grok-client-version"] = os.environ.get("GROK_CLIENT_VERSION", "1.0.100")
    data = None
    if payload is not None:
        headers["Content-Type"] = "application/json"
        data = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(url, data=data, headers=headers, method="POST" if data else "GET")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.status, resp.read(4000).decode("utf-8", "ignore")
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read(4000).decode("utf-8", "ignore")
    except Exception:
        return None, ""


def classify(status, body: str) -> dict:
    """Map an HTTP response to a verdict dict."""
    raw = body or ""
    low = raw.lower()
    if status is None:
        return {"status": "unreachable"}
    if status == 200:
        return {"status": "ok"}
    if status == 402:
        return {"status": "exhausted", "code": _error_code(raw)}
    if status == 429:
        return {"status": "rate_limited"}
    if status in (401, 403):
        if any(hint in low for hint in CREDIT_HINTS):
            return {"status": "exhausted", "code": _error_code(raw)}
        return {"status": "auth"}
    if status == 426:
        return {"status": "unknown", "code": "client_version_rejected"}
    return {"status": "unknown", "code": f"http_{status}"}


def _error_code(body: str) -> str:
    try:
        parsed = json.loads(body)
    except Exception:
        return ""
    for key in ("code", "type", "error"):
        value = parsed.get(key) if isinstance(parsed, dict) else None
        if isinstance(value, str) and value:
            return value[:64]
    return ""


# ---------------------------------------------------------------------- main


def pick_model(base: str, token: str, timeout: float, versioned: bool, attempts: int = 3):
    status, body = request(base + "/models", token, timeout=timeout, versioned=versioned, attempts=attempts)
    if status != 200:
        return None, status, body
    try:
        items = json.loads(body).get("data") or []
    except Exception:
        items = []
    for item in items:
        if isinstance(item, dict) and item.get("id"):
            return item["id"], status, body
    return FALLBACK_MODEL, status, body


def run(args) -> dict:
    auth_path = args.auth_file or os.environ.get("GROK_AUTH_FILE")
    auth_file = Path(os.path.expanduser(auth_path)) if auth_path else Path.home() / ".grok" / "auth.json"
    token, expires_at, source = load_credential(auth_file)
    if not token:
        return {"status": "no_credential", "detail": source}
    if token_expired(expires_at):
        return {"status": "expired"}

    is_api_key = token.startswith("xai-")
    base = args.base or (API_BASE if is_api_key else CLI_BASE)
    versioned = not is_api_key
    timeout = max(1.0, args.timeout)
    attempts = max(1, args.retries)

    model = args.model
    if not model:
        model, models_status, models_body = pick_model(base, token, timeout, versioned, attempts)
        if model is None:
            verdict = classify(models_status, models_body)
            verdict["source"] = source
            return verdict

    payload = {
        "model": model,
        "messages": [{"role": "user", "content": "ping"}],
        "max_tokens": 1,
        "stream": False,
    }
    status, body = request(base + "/chat/completions", token, payload, timeout, versioned, attempts)
    verdict = classify(status, body)
    verdict.update({"model": model, "http": status, "source": source})
    if status in (400, 404) and "model" in (body or "").lower() and model != FALLBACK_MODEL:
        payload["model"] = FALLBACK_MODEL
        status, body = request(base + "/chat/completions", token, payload, timeout, versioned, attempts)
        verdict = classify(status, body)
        verdict.update({"model": FALLBACK_MODEL, "http": status, "source": source})
    return verdict


def main() -> int:
    parser = argparse.ArgumentParser(description="Report remaining Grok quota (one line).")
    parser.add_argument("--json", action="store_true", help="machine readable output")
    parser.add_argument("--model", default=None, help="probe model id")
    parser.add_argument("--base", default=None, help="API base, default auto-detect")
    parser.add_argument("--auth-file", default=None, help="default ~/.grok/auth.json")
    parser.add_argument("--timeout", type=float, default=12.0)
    parser.add_argument("--retries", type=int, default=3, help="transport retries (default 3)")
    args = parser.parse_args()

    verdict = run(args)
    label, exit_code = VERDICTS.get(verdict["status"], VERDICTS["unknown"])

    if args.json:
        out(json.dumps(verdict, ensure_ascii=False))
    else:
        detail = verdict.get("code") or ""
        out(f"{label}（{detail}）" if detail else label)
    return exit_code


if __name__ == "__main__":
    sys.exit(main())
