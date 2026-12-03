---
name: grok-quota
description: >
  Answer "还剩多少额度 / 额度用完了吗 / 还能不能继续调用" for a Grok account.
  Two roles: a machine with credentials serves one HTTP endpoint, a bot asks that
  endpoint and repeats the one-line answer. Use when a quota question arrives or
  when a model call fails with 402/429 and the cause must be confirmed.
metadata:
  short-description: "bot 问一句，本机回一行额度"
---

# Grok Quota

分工固定：**有凭证的一端起服务，bot 只负责问和复述。**

## 一、数据方（本机，持有 xAI 凭证）

**永久方式（推荐）**：双击 `install.bat` 一次。注册当前用户的计划任务 `GrokQuotaServer`，登录后自动启动 `pythonw.exe`，无窗口，进程死了 1 分钟内自动重启，重启电脑依然生效，不需要管理员权限。

- 查看：`python scripts/install.py --status`
- 卸载：双击 `uninstall.bat`
- 日志：`quota-server.log`

**临时方式**：双击 `serve.bat`，或 `python scripts/serve.py --port 8787`，窗口关掉即停。

启动时会在后台预热一次结果，所以 bot 的第一次请求也很快。同一端口重复启动会安静退出，不会抢占端口。

| 请求 | 返回 |
| --- | --- |
| `GET /quota` | `额度：已耗尽（personal-team-blocked:spending-limit）`（纯文本，一行） |
| `GET /quota?format=json` | `{"status":"exhausted","code":"...","text":"额度：已耗尽",...}` |
| `GET /health` | `{"ok":true}` |

结果缓存 `--ttl` 秒（默认 60），bot 连续追问不会重复消耗 token。每次刷新同时写 `quota-status.txt`，同机 bot 也可直接读文件。

## 二、询问方（bot）

用户问额度时，bot 执行：

```bash
curl -s http://127.0.0.1:8787/quota
```

把返回的那一行原样发出，不加解释、不加建议。需要结构化判断时用 `?format=json`，看 `status` 字段：

| status | 含义 | 退出语义 |
| --- | --- | --- |
| `ok` | 有额度 | 0 |
| `exhausted` | 欠费或超额 | 2 |
| `rate_limited` | 限流，不是欠费 | 4 |
| `auth` / `expired` / `no_credential` | 凭证问题 | 3 |
| `unreachable` / `unknown` | 网络或未知 | 5 |

bot 拿不到服务时（连接被拒），直接说"额度服务没开"，不要瞎猜额度。

## 三、跨机

bot 不在本机时：

```bash
python scripts/serve.py --host 0.0.0.0 --port 8787 --token <随机串>
```

bot 侧 `curl -s "http://<ip>:8787/quota?token=<随机串>"`。绑定非本机地址而不给 `--token` 会直接拒绝启动，这是刻意的。

## 四、不起服务也能查

```bash
python scripts/quota.py        # 单次，一行结果
python scripts/quota.py --json # 机器可读
```

Windows 双击 `quota.bat` 等同单次查询。

## 五、bot 自己有一台电脑时（不经本机）

bot 的沙箱里有 Python 且能上网，就把自己当数据方：

```bash
git clone https://github.com/PeanutLiu/grok-quota-skill.git
python grok-quota-skill/scripts/quota.py
```

有 `GROK_TOKEN` 或本地 `~/.grok/auth.json` 时给真实结论；都没有会返回「额度：凭证缺失」，此时不要编造额度，让用户在有凭证的机器上跑 `serve.py` 并把地址给你。

## 硬规则

- 绝不调用 `grok` CLI，也不执行 `grok update`；本 skill 只走 HTTP。
- 绝不打印、回显、上传 token 或 `auth.json` 字段；也不改写 `auth.json`。
- 探测固定 `max_tokens=1`；不要把 ttl 调到 0 来"求实时"，那只是烧 token。
- 回复永远一行。用户追问原因时才展开：欠费去 https://grok.com/?_s=usage ，限流等几分钟，凭证问题重新登录。
- 凭证过期不是故障：`额度：凭证过期` 是有效答案，打开一次 Grok 客户端即可刷新凭证文件。
