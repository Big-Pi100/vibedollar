#!/usr/bin/env python3
"""domestic_check.py — **国内支付/邮件机**的系统级巡检 (2026-09-15 新增)。

为什么需要它: 这台机 (111.230.197.4) 跑着**微信支付网关**(vibedollar-pay:8100) 与
**QQ 邮件代理**(mailproxy:8200), 但此前**没有任何东西在盯它** —— 服务挂了、盘满了、
日志报错, 都只能靠人上去看。业务机的 `ops_check` 只探得到它的**公网可达性**
(§5 探 `https://pay.keyievolution.fun/`), 探不到**内部**状态。
这就是 `docs/core/02-data-model.md` §7 记的"监控盲区"。

设计: **纯标准库** (这台机没有业务机的 venv)、**单行 JSON 到 stdout** (与 `ops_check.py`
同契约 —— 诊断一律走 stderr)、永远 exit 0 (状态写进 JSON, 不靠退出码)。

在**国内机本机**跑:
  python3 domestic_check.py

⚠️ 尚未接线到定时任务 —— 挂 cron 或在运维机侧拉取属 owner 决策 (会动到支付机的 crontab),
   建议命令见 `docs/core/06-ops-runbook.md`。
"""
from __future__ import annotations

import json
import shutil
import socket
import subprocess
import sys
import time

SERVICES = ["vibedollar-pay", "mailproxy", "nginx"]
PORTS = [80, 443, 8100, 8200]
DISK_WARN_PCT = 85
MEM_FREE_WARN_MB = 60

# 外网可达性探测 (2026-10-15 新增) —— 见下 §6 注释
# ⚠️ 预算: 探测总耗时须留出余量(运维机 inspect.py 拉本探针的 timeout 是 120s,
#    其余各段约 5-10s)。N×timeout×2 目标 = 3×8×2 = 最坏 48s。
REACH_N = 3
REACH_TIMEOUT = 8
REACH_BAD_PCT = 80
REACH_MCP_URL = "https://mcp.vibedollar.net/mcp"
REACH_SITE_URL = "https://vibedollar.net/"
REACH_PAYLOAD = ('{"jsonrpc":"2.0","id":1,"method":"initialize","params":'
                 '{"protocolVersion":"2024-11-05","capabilities":{},'
                 '"clientInfo":{"name":"domestic-probe","version":"1.0"}}}')


def sh(cmd: str, timeout: int = 15) -> str:
    try:
        return subprocess.run(cmd, shell=True, capture_output=True, text=True,
                              timeout=timeout).stdout.strip()
    except Exception:  # noqa: BLE001 — 单项失败不该让整份巡检失败
        return ""


def main() -> int:
    out: dict = {}
    issues: list = []

    # 1. 服务
    svc = {}
    for u in SERVICES:
        act = sh("systemctl is-active " + u) or "unknown"
        en = sh("systemctl is-enabled " + u) or "unknown"
        svc[u] = {"active": act, "enabled": en}
        if act != "active":
            issues.append("[service] %s is %s" % (u, act))
        if en != "enabled":
            issues.append("[service] %s not enabled (reboot 后不会起来)" % u)
    out["svc"] = svc

    # 2. 端口 (监听 = 能连上; 只探本机回环, 不碰公网)
    ports = {}
    for p in PORTS:
        s = socket.socket()
        s.settimeout(3)
        try:
            s.connect(("127.0.0.1", p))
            ports[str(p)] = "open"
        except Exception:  # noqa: BLE001
            ports[str(p)] = "closed"
            issues.append("[port] %d 未监听" % p)
        finally:
            s.close()
    out["ports"] = ports

    # 3. 资源
    res = {}
    try:
        du = shutil.disk_usage("/")
        res["disk_pct"] = round(du.used * 100.0 / du.total, 1)
        res["disk_free_gb"] = round(du.free / 1e9, 1)
        if res["disk_pct"] >= DISK_WARN_PCT:
            issues.append("[disk] 使用率 %.1f%% (>=%d%%)" % (res["disk_pct"], DISK_WARN_PCT))
    except Exception:  # noqa: BLE001
        res["disk_pct"] = None
    try:
        with open("/proc/meminfo", encoding="utf-8") as f:
            mi = {}
            for line in f:
                k, _, v = line.partition(":")
                mi[k.strip()] = int((v.strip().split() or ["0"])[0])
        res["mem_total_mb"] = mi.get("MemTotal", 0) // 1024
        res["mem_avail_mb"] = mi.get("MemAvailable", 0) // 1024
        if res["mem_avail_mb"] and res["mem_avail_mb"] < MEM_FREE_WARN_MB:
            issues.append("[mem] 可用内存仅 %dMB" % res["mem_avail_mb"])
    except Exception:  # noqa: BLE001
        pass
    out["res"] = res

    # 4. 近 24h 错误行 (粗筛, 只为"有没有异常"的信号)
    errs = {}
    for u in SERVICES:
        n = sh("journalctl -u " + u + " --since '24 hours ago' --no-pager 2>/dev/null "
               "| grep -ciE 'error|traceback|exception' || true")
        try:
            errs[u] = int(n or 0)
        except ValueError:
            errs[u] = -1
        if errs[u] > 0:
            issues.append("[log] %s 近 24h 有 %d 行错误关键字" % (u, errs[u]))
    out["err_24h"] = errs

    # 5. 支付对账遗留日志的存在性 (只看大小, 不读内容 —— 可能含敏感信息)
    rl = "/opt/vibedollar-pay/reconcile.log"
    try:
        import os
        out["reconcile_log_bytes"] = os.path.getsize(rl)
        out["reconcile_log_age_h"] = round((time.time() - os.path.getmtime(rl)) / 3600.0, 1)
    except Exception:  # noqa: BLE001
        out["reconcile_log_bytes"] = None

    # 6. 外网可达性 —— **「国内视角」** (2026-10-15 新增)
    #    为什么: 业务机与运维机**都在新加坡**, 它们探 mcp.vibedollar.net 走的是海外路径,
    #    永远是绿的; 而国内用户走的是「国际出口 → Cloudflare 边缘」这条最脆弱的链路
    #    (实测 TCP 0.4-0.9s / TLS 0.7-7.8s, 偶发握手超时)。**只有这台国内机看得见**。
    #    只读探测, 无副作用; 单项失败不影响其余段。
    reach = {}
    for _name, _url, _post in (("mcp", REACH_MCP_URL, True), ("site", REACH_SITE_URL, False)):
        _ok, _tts = 0, []
        for _ in range(REACH_N):
            # 注意: 这里**不能**用 % 格式化 —— curl 的 %{http_code} 会被 Python 当成格式符
            _cmd = ("curl -s -o /dev/null -w '%{http_code} %{time_starttransfer}' "
                    "--connect-timeout 5 --max-time " + str(REACH_TIMEOUT) + " ")
            if _post:
                _cmd += ("-X POST -H 'Content-Type: application/json' "
                         "-H 'Accept: application/json, text/event-stream' -d '"
                         + REACH_PAYLOAD + "' ")
            _cmd += "'" + _url + "'"
            _p = sh(_cmd, timeout=REACH_TIMEOUT + 5).split()
            if _p and _p[0] == "200":
                _ok += 1
                try:
                    _tts.append(float(_p[1]))
                except Exception:  # noqa: BLE001
                    pass
        _tts.sort()
        _rate = round(_ok * 100.0 / REACH_N) if REACH_N else 0
        reach[_name] = {
            "ok": _ok,
            "fail": REACH_N - _ok,
            "rate_pct": _rate,
            "p50_ttfb": round(_tts[len(_tts) // 2], 3) if _tts else None,
            "max_ttfb": round(_tts[-1], 3) if _tts else None,
        }
        if _rate < REACH_BAD_PCT:
            issues.append("[reach] %s 国内可达率 %d%% (<%d%%) — 跨境链路异常, 用户可能连不上"
                          % (_name, _rate, REACH_BAD_PCT))
    out["reach"] = reach

    out["issues"] = issues
    out["status"] = "\U0001F534" if issues else "\u2705"
    out["checked_at"] = time.strftime("%Y-%m-%d %H:%M:%S")
    # stdout 恰好一行 JSON (与业务机 ops_check 同契约)
    print(json.dumps(out, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
