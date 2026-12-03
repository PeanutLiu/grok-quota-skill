---
name: grok-quota
description: >
  Check whether the current Grok account still has quota. Use when the user asks
  "还剩多少额度", "额度用完了吗", "还能不能继续调用", "是不是欠费了", or when a model
  call fails with 402/429 and you need to confirm the cause. Runs a one-line probe
  and answers in a single short sentence.
metadata:
  short-description: "查 Grok 剩余额度，一行结论"
---

# Grok Quota

Answer quota questions with one command and one line. No narration.

## Run

```bash
python scripts/quota.py
```

Windows 上若 `python` 不可用，用 `py -3 scripts/quota.py`；人类用户可直接双击仓库根目录的 `quota.bat`。

输出示例：

```
额度：可用
额度：已耗尽（personal-team-blocked:spending-limit）
额度：限流中
额度：凭证失效
额度：凭证过期
额度：凭证缺失
额度：网络不通
```

## Reply rules

1. 只回这一行，或把它塞进一句自然语言（例如"额度已经用完了"），不加解释、不加建议列表。
2. 用户追问原因或怎么恢复时，才补充：
   - `已耗尽` → 充值或订阅 SuperGrok：https://grok.com/?_s=usage
   - `限流中` → 等几分钟再试，不是额度问题
   - `凭证失效 / 凭证过期` → 重新登录 Grok 客户端，或设置 `GROK_TOKEN`
   - `网络不通` → 本地网络或代理问题，与额度无关
3. 不要复述探测过程，不要贴原始 JSON，除非用户明确要 `--json`。

## Machine readable

```bash
python scripts/quota.py --json
```

退出码可直接用于分支判断：

| 退出码 | 含义 |
| --- | --- |
| 0 | 有额度 |
| 2 | 额度耗尽 |
| 3 | 凭证问题（缺失/失效/过期） |
| 4 | 限流 |
| 5 | 网络或未知 |

## Config

| 变量 | 作用 | 默认 |
| --- | --- | --- |
| `GROK_TOKEN` | 直接给 bearer token，优先级最高 | 空 |
| `GROK_AUTH_FILE` | 凭证文件路径 | `~/.grok/auth.json` |
| `GROK_CLIENT_VERSION` | 请求头 `x-grok-client-version` | `1.0.100` |

## Hard rules

- 绝不调用 `grok` CLI，也不执行 `grok update`。本 skill 只走 HTTP。
- 绝不打印、回显、上传 token 或 `auth.json` 的任何字段。
- 探测请求固定 `max_tokens=1`，只花 1 个 token 量级；不要为了"更准"改成正常对话。
