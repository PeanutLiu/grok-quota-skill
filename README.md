# grok-quota

Answer "还剩多少额度" in one line, for AI agents running on a Grok account.

Unlike most quota checkers, this one **never calls the `grok` CLI**. It talks HTTP
directly to the model endpoint, so it works inside a bot / sandbox / container
where the CLI binary is absent.

## 30 seconds

Windows: double-click `quota.bat`. One line appears, press any key to close.
No arguments, no install, no terminal knowledge required.

Everything else: `python scripts/quota.py`.

## Bot asks, this machine answers

If a bot needs the number on demand, run the endpoint instead of the one-shot probe:

```bash
python scripts/serve.py --port 8787      # or double-click serve.bat
```

```bash
curl -s http://127.0.0.1:8787/quota
# 额度：已耗尽（personal-team-blocked:spending-limit）
```

| Route | Returns |
| --- | --- |
| `GET /quota` | one plain-text line |
| `GET /quota?format=json` | `status` / `code` / `text` / `http` |
| `GET /health` | `{"ok":true}` |

Answers are cached for `--ttl` seconds (default 60), so a chatty bot cannot burn
tokens, and the latest line is mirrored to `quota-status.txt` for same-host readers.
Remote bot: `--host 0.0.0.0 --token <secret>`; binding a public interface without a
token is refused on purpose.

## Permanent install (Windows)

Double-click **`install.bat`** once. It registers a per-user Scheduled Task
`GrokQuotaServer` that:

- starts `pythonw.exe` at logon, 10 s delay, no console window,
- restarts within 1 minute if the process dies,
- survives reboots, needs no admin rights, no open terminal.

```bash
python scripts/install.py --status   # task registered? endpoint alive? current answer?
python scripts/install.py --remove   # or double-click uninstall.bat
```

Logs go to `quota-server.log`. The server warms its cache at startup, so the first
bot request is already fast. Starting a second instance on the same port exits
quietly instead of fighting for the socket.

macOS / Linux: run `scripts/serve.py` under systemd or launchd; the installer only
handles Windows Task Scheduler.

### One caveat worth knowing

The service is permanent; the credential may not be. Grok's OIDC access token
expires after a few hours and is refreshed by the Grok client itself, not by this
script (deliberately — it never writes to `auth.json`). While expired, `/quota`
returns `额度：凭证过期`, which is a truthful answer rather than a crash. Opening
the Grok client once refreshes the file. Set `GROK_TOKEN` to an `xai-` API key if
you want a credential that does not expire.

## What it actually reports

xAI does not expose a numeric credit balance over the API. So the skill reports
the only thing that is both authoritative and cheap: whether a real inference
call is accepted right now.

| Verdict | Trigger | Meaning |
| --- | --- | --- |
| `额度：可用` | HTTP 200 | A live call succeeded, quota exists |
| `额度：已耗尽` | HTTP 402 | Credits / subscription exhausted (`spending-limit`) |
| `额度：限流中` | HTTP 429 | Rate limited, quota still fine |
| `额度：凭证失效` | HTTP 401/403 | Token rejected |
| `额度：凭证过期` | local `expires_at` | Re-login needed, no request sent |
| `额度：凭证缺失` | no token found | Nothing to authenticate with |
| `额度：网络不通` | transport error | DNS / proxy / offline (already retried 3×) |
| `额度：无法判断` | unexpected status | Endpoint changed; inspect `?format=json` |

Cost per check: one request with `max_tokens=1`, plus one free `/models` call to
resolve a valid model id. Transport resets are retried (`--retries`, default 3)
so one dropped TLS connection cannot turn a real answer into "网络不通".

## Install

```bash
git clone https://github.com/PeanutLiu/grok-quota-skill.git ~/.grok/skills/grok-quota
```

Or drop the folder anywhere on `PYTHONPATH`-adjacent and point your agent at
`scripts/quota.py`.

Requirements: Python 3.8+, standard library only. No `pip install`.

## Use

```bash
python scripts/serve.py --port 8787          # long-running endpoint for a bot
python scripts/quota.py                      # one-shot
python scripts/quota.py --json
python scripts/quota.py --auth-file /path/to/auth.json --timeout 8
python scripts/quota.py --retries 5           # transport retries, default 3
```

If the bot has its own computer with Python and internet, it can run the probe
itself — clone the repo, run `scripts/quota.py`, and supply `GROK_TOKEN` (or a
local `auth.json`). Without either it answers `额度：凭证缺失`; it must not guess.

Windows: `py -3 scripts/quota.py`.

## Credentials

Resolution order:

1. `GROK_TOKEN` environment variable.
2. `GROK_AUTH_FILE`.
3. `~/.grok/auth.json` — the OIDC record written by the Grok client, parsed in
   place, read-only.

Tokens starting with `xai-` are treated as xAI API keys and routed to
`https://api.x.ai/v1`; everything else goes to the Grok client proxy and carries
the `x-grok-client-version` header the proxy requires (minimum `1.0.13`).

## Exit codes

`0` ok · `2` exhausted · `3` credential · `4` rate limited · `5` network/unknown

Useful in shell:

```bash
python scripts/quota.py >/dev/null || echo "no quota"
```

## Privacy

- The repository contains no credentials, no account identifiers, no absolute paths.
- The script reads your local auth file at runtime and never writes to it.
- Tokens are never printed, logged, or included in `--json` output.

## License

MIT
