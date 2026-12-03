#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Make the quota endpoint permanent on Windows.

    python scripts/install.py             # register + start (survives reboot)
    python scripts/install.py --status
    python scripts/install.py --remove

Registers a per-user Scheduled Task that runs pythonw.exe at logon, hidden,
with restart-on-failure. No admin rights, no service account.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import time
import urllib.request
from pathlib import Path
from xml.sax.saxutils import escape

TASK_NAME = "GrokQuotaServer"
HERE = Path(__file__).resolve().parent
REPO = HERE.parent
SERVE = HERE / "serve.py"


def run(cmd, **kwargs):
    try:
        return subprocess.run(cmd, capture_output=True, text=True, **kwargs)
    except OSError as exc:
        class Blocked:
            returncode = -1
            stdout = ""
            stderr = f"{cmd[0]} 无法执行：{exc}"
        return Blocked()


def current_user() -> str:
    out = run(["whoami"]).stdout.strip()
    return out or f"{Path.home().drive}"


def pythonw() -> str:
    """Pick a stable GUI interpreter; avoid the host app's bundled runtime."""
    candidates = []
    exe = Path(sys.executable)
    candidates.append(exe.with_name("pythonw.exe") if exe.name.lower() == "python.exe" else exe)
    found = shutil.which("pythonw.exe")
    if found:
        candidates.append(Path(found))
    local = Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "Python"
    if local.is_dir():
        candidates.extend(sorted(local.glob("Python3*/pythonw.exe"), reverse=True))

    existing = [c for c in candidates if c.exists()]
    stable = [c for c in existing if ".workbuddy" not in str(c).lower()]
    for pick in stable + existing:
        return str(pick)
    return str(exe)


def task_exists() -> bool:
    return run(["schtasks", "/Query", "/TN", TASK_NAME]).returncode == 0


def probe(port: int, timeout: float = 2.0):
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/health", timeout=timeout) as resp:
            return resp.status == 200
    except Exception:
        return False


def build_xml(user: str, port: int, ttl: float, log_path: str, token: str, host: str) -> str:
    args = [f'"{SERVE}"', "--port", str(port), "--ttl", f"{ttl:g}", "--log", f'"{log_path}"']
    if host not in ("127.0.0.1", "localhost"):
        args += ["--host", host]
    if token:
        args += ["--token", token]

    return f"""<?xml version="1.0" encoding="UTF-16"?>
<Task version="1.2" xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task">
  <RegistrationInfo>
    <Author>{escape(user)}</Author>
    <Description>Grok quota HTTP endpoint for bots (grok-quota-skill)</Description>
  </RegistrationInfo>
  <Triggers>
    <LogonTrigger>
      <Enabled>true</Enabled>
      <UserId>{escape(user)}</UserId>
      <Delay>PT10S</Delay>
    </LogonTrigger>
  </Triggers>
  <Principals>
    <Principal id="Author">
      <UserId>{escape(user)}</UserId>
      <LogonType>InteractiveToken</LogonType>
      <RunLevel>LeastPrivilege</RunLevel>
    </Principal>
  </Principals>
  <Settings>
    <MultipleInstancesPolicy>IgnoreNew</MultipleInstancesPolicy>
    <DisallowStartIfOnBatteries>false</DisallowStartIfOnBatteries>
    <StopIfGoingOnBatteries>false</StopIfGoingOnBatteries>
    <AllowHardTerminate>true</AllowHardTerminate>
    <StartWhenAvailable>true</StartWhenAvailable>
    <RunOnlyIfNetworkAvailable>false</RunOnlyIfNetworkAvailable>
    <IdleSettings>
      <StopOnIdleEnd>false</StopOnIdleEnd>
      <RestartOnIdle>false</RestartOnIdle>
    </IdleSettings>
    <AllowStartOnDemand>true</AllowStartOnDemand>
    <Enabled>true</Enabled>
    <Hidden>true</Hidden>
    <RunOnlyIfIdle>false</RunOnlyIfIdle>
    <WakeToRun>false</WakeToRun>
    <ExecutionTimeLimit>PT0S</ExecutionTimeLimit>
    <Priority>7</Priority>
    <RestartOnFailure>
      <Interval>PT1M</Interval>
      <Count>999</Count>
    </RestartOnFailure>
  </Settings>
  <Actions Context="Author">
    <Exec>
      <Command>{escape(pythonw())}</Command>
      <Arguments>{escape(" ".join(args))}</Arguments>
      <WorkingDirectory>{escape(str(REPO))}</WorkingDirectory>
    </Exec>
  </Actions>
</Task>
"""


def install(args) -> int:
    log_path = str(Path(args.log).resolve()) if args.log else str(REPO / "quota-server.log")
    xml = build_xml(current_user(), args.port, args.ttl, log_path, args.token, args.host)
    xml_file = REPO / ".task.xml"
    xml_file.write_text(xml, encoding="utf-16")

    if task_exists():
        run(["schtasks", "/End", "/TN", TASK_NAME])

    result = run(["schtasks", "/Create", "/TN", TASK_NAME, "/XML", str(xml_file), "/F"])
    xml_file.unlink(missing_ok=True)
    if result.returncode != 0:
        print("注册计划任务失败：")
        print((result.stderr or result.stdout).strip())
        return 1

    start = run(["schtasks", "/Run", "/TN", TASK_NAME])
    if start.returncode != 0:
        print("任务已注册但启动失败：")
        print((start.stderr or start.stdout).strip())
        return 1

    for _ in range(20):
        if probe(args.port):
            break
        time.sleep(1)
    else:
        print(f"任务已注册，但 http://127.0.0.1:{args.port}/health 无响应，查看日志：{log_path}")
        return 1

    print(f"已永久安装：{TASK_NAME}")
    print(f"端点：http://127.0.0.1:{args.port}/quota")
    print(f"日志：{log_path}")
    print("开机登录后自动启动；异常退出 1 分钟后自动重启。")
    return 0


def status(args) -> int:
    if not task_exists():
        print(f"未安装（找不到计划任务 {TASK_NAME}）。运行 python scripts/install.py 安装。")
        return 1
    alive = probe(args.port)
    print(f"计划任务：{TASK_NAME} 已注册")
    print(f"端点状态：{'正常' if alive else '无响应'}")
    if alive:
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{args.port}/quota?format=json", timeout=15) as r:
                data = json.loads(r.read().decode("utf-8"))
            print(f"当前额度：{data.get('text')}")
        except Exception as exc:
            print(f"查询失败：{type(exc).__name__}")
    return 0 if alive else 1


def remove(args) -> int:
    if not task_exists():
        print("未安装，无需移除。")
        return 0
    run(["schtasks", "/End", "/TN", TASK_NAME])
    result = run(["schtasks", "/Delete", "/TN", TASK_NAME, "/F"])
    if result.returncode != 0:
        print((result.stderr or result.stdout).strip())
        return 1
    print("已移除计划任务，端点不再随开机启动。")
    return 0


def parse_args():
    p = argparse.ArgumentParser(description="Permanent Grok quota endpoint (Windows Scheduled Task).")
    p.add_argument("--port", type=int, default=8787)
    p.add_argument("--ttl", type=float, default=60.0)
    p.add_argument("--host", default="127.0.0.1")
    p.add_argument("--token", default="")
    p.add_argument("--log", default="")
    p.add_argument("--status", action="store_true")
    p.add_argument("--remove", action="store_true")
    return p.parse_args()


def main() -> int:
    if sys.platform != "win32":
        print("这个安装脚本只处理 Windows 计划任务；其他平台请用 systemd / launchd 直接托管 scripts/serve.py。")
        return 1
    args = parse_args()
    if not SERVE.exists():
        print(f"找不到 {SERVE}")
        return 1
    if args.remove:
        return remove(args)
    if args.status:
        return status(args)
    return install(args)


if __name__ == "__main__":
    sys.exit(main())
