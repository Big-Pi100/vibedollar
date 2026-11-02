#!/usr/bin/env python3
"""vibedollar 运维巡检 (运维机 43.160.194.26 执行)。

cron 每小时触发 (cron 触发型, 非常驻 — 内存约束 268M)。
SSH 到业务机调 ops_check.py (JSON) → 汇总报告 → QQ SMTP 邮件 + 本地存档。
业务机宕机时仍能独立发邮件 (故障域隔离)。

用法: python3 /opt/vibedollar-ops/scripts/inspect.py [--quiet]
"""
import subprocess, sys, time, smtplib, ssl, json, re
from email.mime.text import MIMEText
from pathlib import Path

BIZ_USER = "ubuntu"
BIZ_HOST = "43.160.214.151"
SSH_KEY = "/home/ubuntu/.ssh/vibedollar_ops"
ENV_PATH = "/opt/vibedollar-ops/.env"
REPORT_DIR = "/opt/vibedollar-ops/reports"
BACKUP_DIR = "/opt/vibedollar-ops/backup"
MAIL_TO = "690861018@qq.com"
# 2026-09-15: 国内支付/邮件机 —— 第二处"监控者盲区" (第一处是运维机自身, 见 6b)。
# 专用密钥由运维机本地生成 (私钥不落别处), 公钥已授权到国内机 authorized_keys。
DOM_USER = "ubuntu"
DOM_HOST = "111.230.197.4"
DOM_KEY = "/home/ubuntu/.ssh/domestic_ops"
DOM_SCRIPT = "/opt/vibedollar-pay/scripts/domestic_check.py"


def load_env():
    env = {}
    p = Path(ENV_PATH)
    if p.exists():
        for line in p.read_text(encoding="utf-8").splitlines():
            if line and not line.startswith("#") and "=" in line:
                k, v = line.split("=", 1)
                env[k.strip()] = v.strip().strip("'\"")
    return env


def ssh(cmd, timeout=40):
    r = subprocess.run(
        ["ssh", "-i", SSH_KEY, "-o", "ConnectTimeout=20",
         "-o", "StrictHostKeyChecking=accept-new",
         f"{BIZ_USER}@{BIZ_HOST}", cmd],
        capture_output=True, text=True, timeout=timeout)
    return r.returncode, r.stdout.strip()


# 2026-09-23 (owner: "巡检报告好像一天都没收到"): 实测根因 = 业务机 ops_check.py 涨到 **128-152 秒**
#   (post_store 622 万行 / comment_store 1107 万行的 COUNT + 31 次 shell 调用), 越过了这里写死的
#   **90 秒**超时 → subprocess.TimeoutExpired **直接抛出** → inspect.py 崩掉 → 既没报告也没邮件
#   (最后一次成功报告: 09-22 21:05)。这类"监控自己挂了没人知道"是 §1.1 静默失效的最坏形态。
#   两处修: ① 超时放宽到 240s (留 1.6x 余量) ② **任何异常都降级成一份 🔴 报告并照常发邮件**。
OPS_CHECK_TIMEOUT = 240
# 2026-10-15 (owner 同意): ops_check **耗时预警线** —— 上限 240s 是"撞死线", 撞上就意味着
#   整份报告提前结束 (见上 §注释: 2026-09-23 那次"一天没收到报告"就是这么来的)。
#   原先 sec_oc **只在失败分支**渲染, 所以"在爬升但还没撞线"的轮次完全看不见 ——
#   等它撞上才发现, 已经丢了好几轮。现在成功轮也渲染耗时, 过 180s (= 上限 75%) 给 🟡。
OPS_CHECK_WARN_S = 180


# 2026-09-23 (owner 同意): SEO **多观测点** —— 业务机探自己公网域名要走 CF 回环 (实测会 000
#   或"200 但 body 空"), 所以让**运维机**也探同一批 URL (不同网络路径), 三处投票:
#   全失败 = 真故障 (🔴), 部分成功 = 抖动 (🟡), 全成功 = 正常。内容指标取**第一个真取到 body 的观测点**。
SEO_URLS = [("home", "/", "200"), ("robots", "/robots.txt", "robots"),
            ("sitemap", "/sitemap.xml", "sitemap"), ("llms", "/llms.txt", "llms")]
# (原 SEO_STATE 状态文件方案已弃用 —— 见 _seo_prev_urls(): 直接读上一份报告, 零额外状态)


def _sh(cmd: str, timeout: int = 20) -> str:
    """本机跑一条 shell (inspect.py 原来没有这个helper —— 2026-09-23 加, 供 SEO 本机探针用)。

    注意: ops_check.py 里有个同名 sh(); inspect.py 这边一直只用 subprocess 直接跑 df/du。
    我第一版 seo_probe_ops 直接调了 sh() → NameError → 运维机这一票恒为空("?")。"""
    try:
        r = subprocess.run(cmd, shell=True, capture_output=True, text=True,
                           timeout=timeout, errors="replace")
        return ((r.stdout or "") + (r.stderr or "")).strip()
    except Exception:  # noqa: BLE001
        return ""


def seo_probe_ops() -> dict:
    """运维机侧的同一批探针 (纯本机 curl, 与业务机不同的出口路径)。"""
    out: dict = {}
    for name, path, kind in SEO_URLS:
        url = "https://vibedollar.net" + path
        code = _sh(f"curl -s -m 12 -o /dev/null -w '%{{http_code}}' '{url}'")
        if code in ("000", ""):
            time.sleep(2)
            code = _sh(f"curl -s -m 12 -o /dev/null -w '%{{http_code}}' '{url}'")
        body = _sh(f"curl -s -m 12 '{url}'") if code == "200" else ""
        d = {"code": code, "body_len": len(body)}
        if kind == "robots":
            d["has_sitemap_ref"] = "Sitemap" in body
        elif kind == "sitemap":
            d["urls"] = body.count("<url>")
        elif kind == "llms":
            d["has_mcp"] = "mcp" in body.lower()
        out[name] = d
    return out


def _seo_prev_urls() -> tuple:
    """**上一份报告**里的 sitemap 条数 (用于"掉一半"回归判定)。

    为什么不写状态文件 (2026-09-23 实测): 我在 `/opt/vibedollar-ops/reports/.seo_state.json` 上
    做了一次读写, 结果**运行时静默没写进去** (函数单独调用却正常 —— 那种"写失败还被 except 吞掉"
    的路径不值得留)。报告本身就是现成的历史: 取倒数第二份 `health-*.md` 里的 `urls=N` 即可,
    没有额外状态, 也不会静默失败。
    """
    try:
        files = sorted(Path(REPORT_DIR).glob("health-*.md"))
        if len(files) < 2:
            return 0, ""
        txt = files[-2].read_text(encoding="utf-8", errors="replace")
        m = re.search(r"urls=(\d+)", txt)
        return (int(m.group(1)) if m else 0), files[-2].name
    except Exception:  # noqa: BLE001
        return 0, ""


def ssh_safe(cmd, timeout=40, label="remote"):
    """ssh 的安全版: 超时/异常**不抛**, 返回 (rc, out, err) —— 让巡检永远能出报告。"""
    t0 = time.time()
    try:
        rc, out = ssh(cmd, timeout=timeout)
        return rc, out, "", round(time.time() - t0, 1)
    except subprocess.TimeoutExpired:
        return -9, "", f"{label} 超时 (>{timeout}s)", round(time.time() - t0, 1)
    except Exception as e:  # noqa: BLE001
        return -8, "", f"{label} 异常: {type(e).__name__}: {str(e)[:120]}", round(time.time() - t0, 1)


def ssh_domestic(cmd, timeout=60):
    """2026-09-15: 到**国内支付/邮件机** (111.230.197.4) 执行命令。

    这台机跑着**微信支付网关**(vibedollar-pay:8100) 与 **QQ 邮件代理**(mailproxy:8200),
    此前没有任何东西在盯它 —— 业务机 ops_check §5 只探得到它的**公网可达性**,
    探不到**内部**状态 (服务死活/磁盘/日志)。

    探针 (docs 见 scripts/ops/domestic_check.py) 跑在**国内机本机** (它查的是本机状态),
    运维机只负责取那份**单行 JSON** —— 与 ops_check 同契约。
    """
    r = subprocess.run(
        ["ssh", "-i", DOM_KEY, "-o", "ConnectTimeout=15",
         "-o", "StrictHostKeyChecking=accept-new",
         f"{DOM_USER}@{DOM_HOST}", cmd],
        capture_output=True, text=True, timeout=timeout)
    return r.returncode, r.stdout.strip()


def send_mail(subject, body, env):
    try:
        msg = MIMEText(body, "plain", "utf-8")
        msg["Subject"] = subject
        msg["From"] = env.get("SMTP_USER", "mr.bigpi100@qq.com")
        msg["To"] = MAIL_TO
        with smtplib.SMTP_SSL(env.get("SMTP_HOST", "smtp.qq.com"),
                              int(env.get("SMTP_PORT", "465")),
                              timeout=30, context=ssl.create_default_context()) as s:
            s.login(env.get("SMTP_USER", "mr.bigpi100@qq.com"),
                    env.get("SMTP_PASS", ""))
            s.sendmail(msg["From"], [MAIL_TO], msg.as_string())
        return True
    except Exception as e:
        print(f"[mail] FAIL: {e}")
        return False


def self_res():
    """运维机自身资源 (2026-09-12 新增)。

    背景: 巡检原先只看业务机资源 (d['res']) — 运维机自己的磁盘占用、备份体积、
    备份是否还在长, 全都不在视野内 (实测运维机 74%、备份 8.9G、11G 可用)。
    运维机磁盘满 = 备份与巡检同时失效, 属"监控者自身失明"盲区 → 本地自查。
    """
    out = {"err": None}
    try:
        r = subprocess.run(["df", "-Pk", "/"], capture_output=True, text=True, timeout=15)
        f = r.stdout.strip().splitlines()[-1].split()
        out["total_gb"] = round(int(f[1]) / 1048576, 1)
        out["used_gb"] = round(int(f[2]) / 1048576, 1)
        out["free_gb"] = round(int(f[3]) / 1048576, 1)
        out["pct"] = int(f[4].rstrip("%"))
    except Exception as e:  # noqa: BLE001
        out["err"] = str(e)[:80]
        return out
    try:
        r = subprocess.run(["du", "-sb", BACKUP_DIR], capture_output=True, text=True, timeout=60)
        out["backup_gb"] = round(int(r.stdout.split()[0]) / 1073741824, 2)
        snaps = sorted(p for p in (Path(BACKUP_DIR) / "data").iterdir() if p.is_dir())
        out["snapshots"] = len(snaps)
        dumps = list((Path(BACKUP_DIR) / "data").glob("*/pg/*.dump"))
        if dumps:
            newest = max(dumps, key=lambda p: p.stat().st_mtime)
            out["newest_dump"] = newest.name
            out["newest_dump_mb"] = round(newest.stat().st_size / 1048576)
            out["dump_age_h"] = round((time.time() - newest.stat().st_mtime) / 3600, 1)
            # 快照里 pg/ 的 dump 份数 >1 说明每日拉取把业务机整套滚动集又抄了一遍
            out["dumps_per_snap"] = len(list(snaps[-1].glob("pg/*.dump"))) if snaps else 0
        # 2026-09-17 (备份分层, owner "落地"): 日备=元数据(在 data/<date>/pg/), 周备=语料全量
        #   (在 backup/full/)。两者的"新鲜度/体积"要分开看 —— 只有一个 dump_age 的话,
        #   元数据每天更新会把"周备已经停跑两周"这种状态完全掩盖掉。
        metas = list((Path(BACKUP_DIR) / "data").glob("*/pg/*meta*.dump"))
        out["meta_count"] = len(metas)
        if metas:
            nm = max(metas, key=lambda p: p.stat().st_mtime)
            out["meta_last_age_h"] = round((time.time() - nm.stat().st_mtime) / 3600, 1)
            out["latest_meta_mb"] = round(nm.stat().st_size / 1048576)
        fulls = list((Path(BACKUP_DIR) / "full").glob("vibedollar_full_*.dump"))
        out["full_count"] = len(fulls)
        if fulls:
            nf = max(fulls, key=lambda p: p.stat().st_mtime)
            out["full_last_age_d"] = round((time.time() - nf.stat().st_mtime) / 86400, 1)
            out["latest_full_mb"] = round(nf.stat().st_size / 1048576)
        out["dump_dir"] = BACKUP_DIR
        out["dump_dir_gb"] = out.get("backup_gb")
    except Exception as e:  # noqa: BLE001
        out["err2"] = str(e)[:80]
    return out


def _mk_flow(v):
    """巡检状态渲染 (2026-09-02 审查 2.9 修复): None(未到点) → ⏳ 不假红;
    True → ✅; False → 🔴。"""
    if v is True:
        return "✅"
    if v is None:
        return "⏳ 未到点"
    return "🔴"


def _mk_n(v):
    """数值渲染 (2026-09-02 审查 2.9 修复): -1/None(采集异常) → N/A
    — 不伪装真实数据 (假绿/假红疲劳根因)。"""
    if v is None or v == -1:
        return "N/A"
    return str(v)


def main():
    quiet = "--quiet" in sys.argv
    env = load_env()
    ts = time.strftime("%Y-%m-%d %H:%M")
    ts_file = time.strftime("%Y%m%d-%H%M")
    issues = []

    # 业务机可达 + 远端检查 (超时不抛异常; 见 ssh_safe 的注释)
    rc, out, err_oc, sec_oc = ssh_safe("python3 /opt/vibedollar/ops/ops_check.py",
                                       timeout=OPS_CHECK_TIMEOUT, label="ops_check")
    # 营销巡检 (2026-08-31 — mkt_check.py — 10 项 — 独立 JSON)
    rc_m, out_m, _err_m, _sec_m = ssh_safe("python3 /opt/vibedollar/ops/mkt_check.py",
                                           timeout=120, label="mkt_check")
    # 国内支付/邮件机 (2026-09-15) —— 第二处监控盲区。
    # 失败**不阻断**整份报告 (业务机才是主链路): 降级成 🔴/🟡 进 issues, 段落照常渲染。
    # 2026-10-15: 探针新增「外网可达性(国内视角)」段, 耗时增加 —— timeout 60 -> 120。
    try:
        rc_d, out_d = ssh_domestic("python3 " + DOM_SCRIPT, timeout=120)
    except Exception as _e:  # noqa: BLE001
        rc_d, out_d = -9, ""
    # 采集/养号 巡检 (2026-09-23 owner: "做成巡检"): 档案探针 / 采集量 / 养号效果 / 达人覆盖。
    #   失败的读法与其他段一致 —— 降级成 🟡 进 issues, 不让整份报告挂掉。
    # SEO 第二观测点 (运维机本机 curl; 失败不阻断 —— 只是少一个投票人)
    try:
        _ops_seo = seo_probe_ops()
    except Exception as _oe:  # noqa: BLE001
        _ops_seo = {}
        print(f"[seo] 运维机侧探针失败: {str(_oe)[:80]}")
    rc_n, out_n, err_n, _sec_n = ssh_safe("python3 /opt/vibedollar/ops/monitor_check.py",
                                          timeout=180, label="monitor_check")
    dn: dict = {}
    if rc_n == 0 and out_n.strip():
        try:
            dn = json.loads(out_n.strip().splitlines()[-1]).get("monitor", {})
        except Exception:  # noqa: BLE001
            dn = {"status": "🟡", "err": "monitor_check 输出非 JSON"}
    elif err_n:
        dn = {"status": "🟡", "err": err_n}
    else:
        dn = {"status": "🟡", "err": "monitor_check 返回空 (rc=%s)" % rc_n}
    dd: dict = {}
    if rc_d == 0 and out_d.strip():
        try:
            dd = json.loads(out_d.strip().splitlines()[-1])
        except Exception:  # noqa: BLE001
            dd = {"status": "🟡", "err": "domestic_check 输出非 JSON"}
    else:
        dd = {"status": "🔴", "err": f"不可达或检查失败 (SSH rc={rc_d})"}
    if rc != 0 or not out.strip():
        _why = err_oc or f"SSH rc={rc}"
        body = (f"# vibedollar 巡检报告 {ts}\n\n"
                f"## 🔴 业务机检查失败 ({_why}, 耗时 {sec_oc}s)\n"
                f"{out[:200]}\n\n"
                f"- ops_check 本次耗时 **{sec_oc}s** / 上限 {OPS_CHECK_TIMEOUT}s"
                f"{'（**逼近上限** — 该给它减负了）' if sec_oc > OPS_CHECK_TIMEOUT * 0.8 else ''}\n"
                f"\n备份数据在运维机 /opt/vibedollar-ops/backup/（不受影响）。")
        Path(REPORT_DIR).mkdir(parents=True, exist_ok=True)
        Path(f"{REPORT_DIR}/health-{ts_file}.md").write_text(body, encoding="utf-8")
        print(body)
        if not quiet:
            send_mail(f"[vibedollar巡检] {ts} 🔴", body, env)
        return 1

    try:
        d = json.loads(out)
    except Exception as e:
        body = f"# vibedollar 巡检报告 {ts}\n\n## 🔴 检查输出解析失败\n{str(e)}"
        print(body)
        Path(REPORT_DIR).mkdir(parents=True, exist_ok=True)
        Path(f"{REPORT_DIR}/health-{ts_file}.md").write_text(body, encoding="utf-8")
        # P3 卫生 (2026-09-03): 原解析失败只 print 不发邮件 — 巡检邮件断 —
        # 解析失败本身即 🔴 (ops_check 输出非 JSON — 需修) — 发告警邮件
        if not quiet:
            send_mail(f"[vibedollar巡检] {ts} 🔴 解析失败", body, env)
        return 1
    dm = {}
    if rc_m == 0 and out_m.strip():
        try:
            dm = json.loads(out_m).get("mkt", {})
        except Exception:  # noqa: BLE001
            # P3 卫生 (2026-09-03): 原静默 {} — mkt_check JSON 坏 → 营销段
            # 缺失无告警 — 显式 🟡 (营销巡检自身报错需可见)
            dm = {"status": "🟡",
                  "issues": [["🟡", "mkt_check 输出 JSON 解析失败"]]}
    elif rc_m != 0:
        dm = {"status": "🔴", "issues": [["🔴", "mkt_check 调用失败"]]}

    # 0. 营销系统 (mkt_check — 2026-08-31)
    for lvl, msg in (dm.get("issues") or []):
        issues.append((lvl, f"[营销] {msg}"))

    # 1. 服务
    svc = d.get("svc", {})
    for s, st in svc.items():
        if st != "active":
            issues.append(("🔴", f"服务 {s}: {st}"))

    # 2. 调度心跳
    hb = d.get("hb", {})
    now = time.time()
    # tick 是否新鲜 (决定"pull 慢"该判 🟡 还是 🔴) —— 先算, 供循环里用
    _tick_fresh = False
    # 2026-11-02 修: **优先用 ops_check 在采集时刻算好的 age_s**, 不要用 inspect 的 now 重算。
    #   起因: 巡检一轮要 ~5 分钟 (ops_check 45s + SSH 取数 + 渲染 + 发邮件),
    #   于是 `now(渲染时) - ts(采集时读到的 tick)` 必然 > 5min ——
    #   实测 11-02 23:05 那份报告: tick=23:04:22 当时 age 仅 ~40s(完全正常),
    #   但渲染在 23:09-23:10 才完成, 被判成「调度存活心跳停摆 5min 🔴」, **每轮必报**。
    #   与 10-30 的 _EXPECT 误报同一病根: **判据的时间基准与数据源不同步**。
    #   旧数据(无 age_s)仍回落到 ts 重算, 保证兼容。
    def _age_min(info):
        _s = info.get("age_s")
        if isinstance(_s, (int, float)):
            return _s / 60.0
        try:
            return (now - time.mktime(time.strptime(info["ts"], "%Y-%m-%d %H:%M:%S"))) / 60
        except Exception:  # noqa: BLE001
            return None

    _ti = hb.get("tick") or {}
    _ta = _age_min(_ti) if _ti.get("ts") else None
    _tick_fresh = (_ta is not None and _ta <= 5)
    for evt, info in hb.items():
        if not info:
            issues.append(("🟡", f"{evt} 无记录"))
            continue
        age = _age_min(info)
        if age is None:
            continue
        # 2026-09-08 (巡检改进): 判据重构 — 旧 pull_sub age>15min → 🔴 在
        # 无到期 sub/24h 周期时合法静默数小时必误报; 而真摄入停滞 (到期
        # sub 全失败 pulled=0 — 09-07 dirty last_post_ids 实证 1232 到期 9h
        # 未拉) 时 pull_sub 同样静默 → 需到期数区分。
        # ① **存活心跳 (tick)**: v3-backend 的独立守护线程每 60s 写, 与"这一轮在干什么"解耦。
        #    tick 停 >5min = 进程真宕/卡死 (🔴);  tick 正常但 pull 慢 = **上游/档案拖慢** (🟡)。
        #    (旧写法只看 pull: 实测 2026-09-23 夜里 archive ReadTimeout 风暴让一轮 pull 花
        #     15-25 分钟, 于是连报 5 次 "调度主心跳停摆 15/37/25/15/19min" —— 全是假红,
        #     同期 systemd NRestarts=0、主循环正常 sleep。)
        if evt == "tick" and age > 5:
            issues.append(("🔴", f"调度存活心跳停摆 {int(age)}min (v3-backend 宕/卡死)"))
        # ② pull_sub 停滞 = 有到期 active sub (due_n>0) 且无拉取明细 >40min;
        #    due_n=0 (无到期) → 静默合法不告警; due_n=-1/缺失 (旧 ops_check)
        #    → 🟡 数据不完整 (升级提示, 不按停滞误报)
        # ①b 取货腿慢 (不是宕机): tick 正常而 pull 停 >15min —— 附 pull 的最近详情便于判因
        if evt == "pull" and age > 15:
            if _tick_fresh:
                issues.append(("🟡", f"取货腿慢 {int(age)}min (调度心跳正常 — 多为上游/档案拖慢; "
                                     f"最近一轮: {str(info.get('detail') or '')[:60]})"))
            else:
                # 兼容还没升级到带 tick 的进程: 按旧口径判宕机
                issues.append(("🔴", f"调度主心跳停摆 {int(age)}min (v3-backend 宕/卡死)"))
        if evt == "pull_sub":
            due = info.get("due_n")
            if due is None or due == -1:
                issues.append(("🟡", "pull_sub 缺 due_n (ops_check 版本旧 — 需同步升级)"))
            elif due > 0 and age > 40:
                issues.append(("🔴", f"摄入停滞: {due} 个到期订阅 {int(age)}min 无拉取明细"))
        if evt in ("pipeline", "guard") and age > 60:
            issues.append(("🟡", f"{evt} 超 60min 未跑 ({int(age)}min)"))
        # 2026-09-09 (C-2): 词搜腿退役 — words 事件不再产生, 移除心跳判据
        # (2026-09-11: 池外定向 = 加清单 → 服务端排队取货; 词全语料匹配看 pipeline。
        #  原 vibe_search_probe 同步拉取探针已下线)
        # 历史: P3 (2026-09-03) words 间隔 2h 阈值必误报 → 放宽 170min;
        # 现整腿退役, words age 恒大 → 若保留必每轮 🟡 误报。

    # 3. 数据
    dt = d.get("data", {})
    # 2026-09-09 (C-2): word_queue failed 占比判据移除 — 词搜腿退役后无排期
    # 消费, word_pending/failed 失去"搜索健康"语义 (ops_check 同步移除数据项)。
    # 2026-09-17 (owner: "修那条误诊告警"): 原此处按 lead_sent > 20 报"候选积压"——
    #   与 mkt_check §13b 的 sent 判据**同一事实报两次** (阈值 20 vs 50), 且同样只看绝对值。
    #   现 sent 堆积的判定权**归 mkt_check**: 它同时取 24h 判分量/相关量, 能区分
    #   "正常在途 / 判分链停摆 / 判定质量异常"三种情形。
    #   此处不再报 (字段 lead_sent 仍照常渲染在"数据健康"段, 明细不缺)。

    # 4. 邮件链路
    mail = d.get("mail", {})
    if int(mail.get("env_ok", 0) or 0) < 3:
        issues.append(("🔴", "SMTP 配置缺失"))
    if int(mail.get("send_fail_24h", 0) or 0) > 0:
        issues.append(("🔴", f"24h 邮件发送失败 {mail.get('send_fail_24h')} 次"))

    # 5. 付款链路
    pay = d.get("pay", {})
    for name, code in pay.items():
        try:
            c = int(code)
            if c >= 500 or c == 0:
                # 自家域名 (mcp_host) 走 CF 回环, 000 多为抖动 → 🟡; 真·外部付款端点 5xx/000 = 🔴
                if name == "mcp_host":
                    issues.append(("🟡", f"自家主机 {name}: 不可达 (业务机探公网域名的回环抖动)"))
                else:
                    issues.append(("🔴", f"付款端点 {name}: HTTP {code}"))
        except ValueError:
            # 'down' = curl 000/超时
            if name == "mcp_host":
                issues.append(("🟡", "自家主机 mcp_host: 不可达 (回环抖动, 非付款故障)"))
            else:
                issues.append(("🔴", f"付款端点 {name}: {code} (不可达)"))

    # 6. 资源
    res = d.get("res", {})
    try:
        if int(str(res.get("disk_pct", "?").rstrip("%")) ) > 85:
            issues.append(("🟡", f"磁盘 {res.get('disk_pct')}"))
    except Exception:
        pass

    # 6b. 运维机自身 (2026-09-12 — 监控者盲区)
    sr = self_res()
    if sr.get("err"):
        issues.append(("🟡", f"运维机自查失败: {sr['err']}"))
    else:
        if sr["pct"] > 92 or sr["free_gb"] < 3:
            issues.append(("🔴", f"运维机磁盘 {sr['pct']}% (剩 {sr['free_gb']}G) — 备份将失败"))
        elif sr["pct"] > 85:
            issues.append(("🟡", f"运维机磁盘 {sr['pct']}% (剩 {sr['free_gb']}G)"))
        # 备份分层判据 (2026-09-17): 元数据 30h / 全量 10-21 天 / 目录 15-25G ——
        # 阈值口径统一在 store_alerts.py (与业务机 ops_check 同一套, 可单测)。
        # 原先这里是 ad-hoc 的 dump_age 36/72h; 分层后"元数据每天更新"会掩盖"周备停跑",
        # 所以必须 meta 与 full 分开看。
        # 2026-09-19 (备份静默事故): 生产者**自报**状态 —— 业务机 ops/pg_backup.sh 的
        #   EXIT trap 会把 status/stage/rc/detail 写进 data/backups/backup.status。
        #   有它就能把"元数据 48h 未更新 (备份可能没跑)"直接落成"生产者失败 meta rc=126"。
        #   ⚠️ SSH 不通 / 文件不存在时**不注入**这些键 —— 判据退回到"看 dump 龄",
        #   不能因为读不到就判失败 (读不到 ≠ 健康, 但也不等于失败)。
        try:
            _prc, _pout = ssh("cat /opt/vibedollar/data/backups/backup.status 2>/dev/null",
                              timeout=25)
            for _pln in (_pout or "").splitlines():
                if "=" in _pln:
                    _pk, _pv = _pln.split("=", 1)
                    sr["producer_" + _pk.strip()] = _pv.strip()
        except Exception:  # noqa: BLE001
            pass
        try:
            from store_alerts import dump_alerts as _dump_alerts
            for _lvl, _msg in _dump_alerts(sr):
                issues.append((_lvl, _msg))
        except Exception as _de:  # noqa: BLE001
            issues.append(("🟡", f"备份判据模块不可用: {str(_de)[:50]}"))
        # 备份去重体检: 单快照含 >1 份 dump = 每日拉取在抄整套滚动集 (空间浪费 N 倍)
        if (sr.get("dumps_per_snap") or 0) > 1:
            issues.append(("🟡", f"备份快照内含 {sr['dumps_per_snap']} 份 dump (应 1 份 — 拉取未去重)"))

    # 6c. 国内支付/邮件机 (2026-09-15 — 第二处监控盲区, 同 6b 的性质)
    #   跑着微信支付网关(8100)+QQ 邮件代理(8200)。此前**无人盯** —— 服务挂/盘满/日志报错
    #   都只能靠人上去看。现由运维机每小时拉一次本机探针。
    if dd.get("err"):
        _dlvl = "🔴" if dd.get("status") == "🔴" else "🟡"
        issues.append((_dlvl, f"国内支付机: {dd['err']}"))
    else:
        for _it in (dd.get("issues") or []):
            issues.append(("🟡", f"国内支付机 {_it}"))

    # 8. SEO/GEO 告警 (每日基础检查)
    seo = d.get("seo", {}) or {}
    if isinstance(seo, dict) and seo.get("err"):
        # 探针自己失败必须可见 (2026-09-23: 一个 NameError 让整段 SEO 静默空掉, 报告里啥都没有)
        issues.append(("🟡", f"SEO 探针执行失败: {seo.get('err')} (本段数据缺失, 非站点故障)"))
    _seo_prev_urls_n, _seo_prev_file = _seo_prev_urls()
    _seo_cur_urls = 0
    _seo_view: dict = {}
    for name, _path, _kind in SEO_URLS:
        item = seo.get(name) if isinstance(seo.get(name), dict) else {}
        loc = _ops_seo.get(name) or {}
        _v = {"业务机": str(item.get("code") or "?"),
              "源站": str(item.get("origin_code") or "?"),
              "运维机": str(loc.get("code") or "?")}
        _ok = [k for k, c in _v.items() if c == "200"]
        if not _ok:
            issues.append(("🔴", f"SEO {name}: **三个观测点全部失败** "
                                 f"({'; '.join('%s=%s' % (k, c) for k, c in _v.items())}) — 站点真故障"))
        elif len(_ok) < len(_v):
            _bad = [k for k, c in _v.items() if c != "200"]
            issues.append(("🟡", f"SEO {name}: 观测点不一致 ({'; '.join('%s=%s' % (k, c) for k, c in _v.items())})"
                                 f" — {'/'.join(_bad)} 侧抖动, 至少一侧可达"))
        # 内容指标: 优先取**真取到 body**的观测点 (运维机 → 业务机外部 → 业务机源站)
        _ct: dict = {}
        if loc.get("body_len"):
            _ct = {k: loc.get(k) for k in ("has_sitemap_ref", "urls", "has_mcp")}
            _ct_src = "运维机"
        elif str(item.get("body_src") or "") in ("external", "origin"):
            _ct = {k: item.get(k) for k in ("has_sitemap_ref", "urls", "has_mcp")}
            _ct_src = "业务机源站" if item.get("body_src") == "origin" else "业务机外部"
        else:
            _ct_src = ""
        _seo_view[name] = {"codes": _v, "ct": _ct, "ct_src": _ct_src, "kind": _kind}
        if _kind == "robots" and _ct and not _ct.get("has_sitemap_ref"):
            issues.append(("🟡", "robots.txt 缺 Sitemap 引用"))
        if _kind == "sitemap" and _ct:
            _seo_cur_urls = int(_ct.get("urls") or 0)
            if _seo_cur_urls == 0:
                issues.append(("🟡", "sitemap.xml 空 (内容取自 %s)" % (_ct_src or "?")))
    # sitemap 条目数**回归**判定 (2026-09-23 owner 同意): 掉到上一次的一半以下 → 生成器/部署漏页
    _pu = int(_seo_prev_urls_n or 0)
    if _seo_cur_urls and _pu and _seo_cur_urls < _pu / 2:
        issues.append(("🟡", f"sitemap 条目数从 {_pu} 掉到 {_seo_cur_urls} (< 一半) — "
                             f"生成器/部署可能漏页 (上一份报告 {_seo_prev_file or '?'})"))
    biz = d.get("biz", {}) or {}
    if biz.get("err"):
        issues.append(("🟡", f"业务指标读取失败: {biz['err'][:40]}"))
    # 🔴 付费事件但未入账 (P0 型: creem 事件 unhandled)
    if int(biz.get("creem_events", 0) or 0) > 0 and int(biz.get("creem_unhandled", 0) or 0) > 0:
        issues.append(("🔴", f"付费事件 {biz.get('creem_events')} 条, 未处理 {biz.get('creem_unhandled')} 条 (付款链路)"))
    # 🟡 订阅付费但无活跃订阅 (订阅型付费应置 tier)
    if int(biz.get("subs_active", 0) or 0) == 0 and int(biz.get("credit_today_n", 0) or 0) > 0:
        issues.append(("🟡", "今日有充值但无活跃订阅 (onetime 充值属正常, 观察)"))
    # 🟡 获客停滞: 今日注册 0 且邮件链路正常
    if int(biz.get("users_today", 0) or 0) == 0 and int(mail.get("env_ok", 0) or 0) >= 3:
        issues.append(("🟡", "今日注册 0 (获客停滞信号, 非故障)"))

    # 语料接力 (C2→C6→C2'→P1→P2) — 2026-09-12
    # 背景: 这条链路原先**完全不在巡检视野** (进度只写文件日志, 不写 run_log);
    # 进程级崩溃有 systemd 兜底, 但"进程活着、进度停滞"必须靠这里发现。
    pool = d.get("pool", {}) or {}
    if pool.get("status") == "🔴" or pool.get("alert"):
        issues.append(("🔴" if pool.get("status") == "🔴" else "🟡",
                       f"[语料] {pool.get('alert') or '接力异常'}"))
    if isinstance(svc.get("pool-phase"), str) and svc.get("pool-phase") != "active":
        issues.append(("🔴", f"[语料] 接力服务 pool-phase: {svc.get('pool-phase')}"))
    if pool.get("catalog_remaining") and not pool.get("catalog_fetched_1h"):
        _sm = pool.get("catalog_stale_min")
        # 2026-10-30 (owner 批"1、2、3都做"): **只在当前阶段是 C2 腿时才判**。
        #   阶段映射 (_STAGE_NAME, ops_check L1585): 1=C2 体量回填 / 3=C2' 新行体检
        #   —— 只有这两个阶段真正推进 C2 体检。2/4/5/6 本来就不跑 C2,
        #   "零进展"是**轮转的必然结果**, 不是停滞。
        #   旧判据不看阶段 ⇒ 阶段5(P2 深池)一跑就常驻假警 —— 实测 10-30 报"上次 68 分钟前"
        #   时正是阶段5, 而 C2 只剩 99 行待补, 根本没停滞。
        #   (报告自己的对照注释里就写着「C2 不在跑时该口径严重高估」, 判据没跟上。)
        #   阶段读不到(None)时也不报 —— 宁可交给别的腿兜底, 不要常驻假警。
        _st = pool.get("stage")
        if isinstance(_sm, int) and 60 <= _sm <= 120 and _st in (1, 3):
            issues.append(("🟡", f"[语料] C2 近 1 小时零进展 (上次 {_sm} 分钟前, "
                                 f"当前阶段{_st} {pool.get('stage_name', '')})"))
    # P3-a (2026-09-18): 阶段2 (C6 分带腿) 的**收尾归因** —— ops_check 一直在采
    #   OUT["catalog_c6"], 但报告里**没有任何一处渲染或告警** (只躺在 JSON 里 =
    #   采了没人看)。现在把它的判级进异常汇总, 明细在接力段渲染。
    c6i = d.get("catalog_c6") or {}
    if c6i.get("alert"):
        issues.append((c6i.get("status") or "🟡", f"[C6] {c6i['alert']}"))
    # 2026-09-18 (阶段6): rules 补齐腿 —— 同上, 采了 (OUT["rules_leg"]) 就必须进异常汇总,
    #   否则又是"采了没人看"。owner 口径: rules 是触达不可或缺的数据, 断了要立刻看见。
    rli = d.get("rules_leg") or {}
    if rli.get("alert"):
        issues.append((rli.get("status") or "🟡", f"[规则腿] {rli['alert']}"))

    # 语料库健康 (post_store / comment_store) — 2026-09-13 owner 定调:
    #   "所有服务根基是这两张表的数据健康" → 新鲜度/锁/清理/锚点四类判定入告警。
    store = d.get("store", {}) or {}
    # 2026-10-15: 允许 level="" 的**信息项** —— 只进正文留痕, **不进异常汇总**
    #   (否则"正常 churn"这类结论会挂着 🟡 每天刷屏 → 长期挂黄 = 大家学会忽略黄色)。
    _store_info = []
    for _al in (store.get("alerts") or []):
        _lv = str(_al.get("level") or "")
        if _lv in ("🔴", "🟡"):
            issues.append((_lv, f"[根基] {_al.get('msg')}"))
        else:
            _store_info.append(str(_al.get("msg") or ""))
    if store.get("err"):
        issues.append(("🟡", f"[根基] 语料库健康读取失败: {str(store.get('err'))[:60]}"))

    # systemd/cron 脚本漂移 (2026-09-13 owner 定调 ③) — 事故: 未入库的
    # _pool_phase_supervisor.sh 被旧版覆盖, 删掉 C6/C2' 两个阶段
    sd = d.get("script_drift", {}) or {}
    if sd.get("status") == "🔴" or sd.get("alert"):
        issues.append(("🔴" if sd.get("status") == "🔴" else "🟡",
                       f"[漂移] {sd.get('alert') or 'systemd 脚本漂移'}"))
    for _p in (sd.get("drift") or [])[:4]:
        issues.append(("🔴", f"[漂移] {_p} (线上 ≠ 仓库)"))

    # 反向漂移 (2026-09-19 owner 定调): 正向比对只看"仓库→线上", **线上多出来的
    # 文件看不见** —— 三个从未入库的 provider 文件就是这么潜伏下来的。
    # 这里只汇总 (明细在正文"部署漂移"段)。
    rv = d.get("reverse_drift", {}) or {}
    if rv.get("status") not in ("✅", "", None):
        issues.append((rv.get("status") or "🟡", "[反向漂移] " + str(
            rv.get("alert") or rv.get("err") or "线上有、仓库没有的文件")))
    for _p in (rv.get("extra") or [])[:4]:
        issues.append(("🟡", "[反向漂移] " + str(_p) + " (线上有 / 仓库无)"))

    # 运维脚本归属卫生 (2026-09-12 owner 定调: 运维脚本只待在运维机)
    # 业务机上出现多余运维文件 → 🟡; 出现遮蔽 stdlib 的 scripts/inspect.py → 🔴
    hyg = d.get("ops_hygiene", {}) or {}
    if hyg.get("misplaced"):
        _m = hyg["misplaced"]
        _n = hyg.get("misplaced_n") or len(_m)
        _lvl = "🔴" if any("stdlib" in str(x) for x in _m) else "🟡"
        # 2026-09-14: 原来只打 `_m[:3]` 且不带总数 —— 业务机实际有 15 项多余脚本时
        # 报告只显示 3 项, 规模被藏住了。现在**总数进标题**, 明细仍只列前 3 条。
        _more = "" if _n <= 3 else f" (共 {_n} 项, 只列前 3)"
        issues.append((_lvl, f"[归属] 业务机有多余运维脚本: "
                             f"{', '.join(str(x) for x in _m[:3])}{_more}"))

    # 巡检自身耗时 (2026-10-15 owner 同意): 见 OPS_CHECK_WARN_S 的注释 ——
    #   ops_check 从 2026-09 的 128-152s 一路爬到 2026-10-15 的 190-225s, 而
    #   **成功轮完全看不见**这个趋势 (sec_oc 只在失败分支渲染)。现在过线即报 🟡。
    if sec_oc and sec_oc > OPS_CHECK_WARN_S:
        issues.append(("🟡", f"ops_check 耗时 {sec_oc}s (超预警线 {OPS_CHECK_WARN_S}s / "
                             f"上限 {OPS_CHECK_TIMEOUT}s — 它在变慢, 该减负了)"))

    # 业务机备份 (2026-10-15): ops_check **一采就是一年多**, 而 inspect **从不渲染**
    #   这个段 —— 典型的"采了没人看"。判据修复 (2026-10-15, 见 ops_check §11) 与渲染
    #   一起做, 否则修了也白修。
    _bk = d.get("backup") or {}
    if _bk.get("status") and _bk.get("status") != "✅":
        issues.append((_bk.get("status") if _bk.get("status") in ("🔴", "🟡") else "🟡",
                       "[备份] " + str(_bk.get("alert") or _bk.get("err") or "备份状态异常")))
    _bkl = "- 业务机备份: %s" % (_bk.get("status") or "(无数据)")
    if _bk.get("latest"):
        _bkl += " %s (%.1fh 前 · %.0fMB · meta %s 份)" % (
            _bk.get("latest"), _bk.get("age_h") or -1,
            _bk.get("size_mb") or 0, _bk.get("meta_count"))
    if _bk.get("full_age_d") is not None:
        _bkl += " | 周备 %.0f 天前 (%s 份)" % (_bk.get("full_age_d"), _bk.get("full_count"))
    if _bk.get("producer") and _bk.get("producer") != "?":
        _bkl += " | 生产者 %s" % _bk.get("producer")
    if _bk.get("legacy_flat_n"):
        _bkl += " | ⚠️ 遗留扁平 dump %s 个 (%.0fMB, 可回收)" % (
            _bk.get("legacy_flat_n"), _bk.get("legacy_flat_mb") or 0)
    if _bk.get("alert"):
        _bkl += " — %s" % _bk.get("alert")

    # 汇总
    status = "🔴 异常" if any(l == "🔴" for l, _ in issues) else (
        "🟡 警告" if issues else "✅ 正常")
    L = [f"# vibedollar 巡检报告 {ts}  [{status}]",
         f"- 体检耗时: ops_check {sec_oc}s / 上限 {OPS_CHECK_TIMEOUT}s"
         + (f" ⚠️ 超预警线 {OPS_CHECK_WARN_S}s"
            if sec_oc and sec_oc > OPS_CHECK_WARN_S else ""),
         _bkl,
         "\n## 服务状态"]
    for s, st in svc.items():
        L.append(f"- {'✅' if st == 'active' else '🔴'} {s}: {st}")
    L.append("\n## 调度心跳")
    for evt, info in hb.items():
        if info:
            det = f" | {info.get('detail','')}" if info.get("detail") else ""
            due = ""
            # 2026-09-08: pull_sub 行附到期订阅数 (判定上下文 — due_n 缺失
            # 显示 ? 提示 ops_check 版本旧)
            if evt == "pull_sub":
                _d = info.get("due_n")
                due = f" | 到期sub={_d}" if _d is not None else " | 到期sub=?(旧版)"
            L.append(f"- {evt}: {info['ts']} ok={info['ok']}{det}{due}")
        else:
            L.append(f"- {evt}: (无)")
    # 语料接力 (C2→C6→C2'→P1→P2) — 2026-09-12 新增
    # (必须放在心跳 for/else **之后** —— 插在中间会把循环的 if/else 拆开)
    if pool:
        L.append("\n## 语料接力 (C2→C6→C2'→P1→P2)")
        if pool.get("err"):
            L.append(f"- ⚠️ 读取失败: {pool.get('err')}")
        else:
            # 2026-09-16 (A): **当前阶段 + 阶段内耗时** —— 直接观测接力走到哪一步。
            #   原先这一段只能靠"C2 体检"侧面推, 而 **P1/P2 根本不写 sub_catalog** →
            #   P1/P2 期间必然显示"停滞", 完全看不出卡在哪个阶段(2026-09-15 那次就是)。
            if pool.get("stage"):
                _sage = pool.get("stage_age_min")
                L.append(f"- 当前阶段: 阶段{pool['stage']} {pool.get('stage_name','')}"
                         + (f" (已 {_sage} 分钟)" if _sage is not None else ""))
            _rem = pool.get("catalog_remaining", "?")
            L.append(f"- C2 体检: {pool.get('catalog_fetched','?')}/{pool.get('catalog_total','?')}"
                     f" ({pool.get('catalog_done_pct','?')}%) | 剩余 {_rem}"
                     f" | 近 1 小时 +{pool.get('catalog_fetched_1h','?')}"
                     f" | 上次 {pool.get('catalog_stale_min','?')} 分钟前")
            if pool.get("catalog_last_ts"):
                L.append(f"- 最近体检时间: {pool.get('catalog_last_ts')}")
            # 2026-09-16 (B): P1/P2 **子任务成败比** —— 这次真正的信号 (✗3,319/✓1)
            for _tg in ("P1", "P2"):
                if pool.get(_tg + "_bad") is not None:
                    _line = (f"- {_tg} 子任务: ✓{pool.get(_tg + '_ok', 0)} "
                             f"/ ✗{pool.get(_tg + '_bad', 0)}")
                    if pool.get(_tg + "_bad"):
                        _line += f" — 末条: {pool.get(_tg + '_last_err', '')[:80]}"
                    L.append(_line)
            # 2026-09-16 (D): 轮转游标 + 入库量 —— owner: "复核游标推进和入库量在巡检中检视"
            #   判据换成"轮转扫过一遍"之后, 这两项才是回答"还在推进吗/真的入库了吗"的
            #   直接信号 (mtime 只能证明子进程在写输出 —— P1 那种"取货在跑、零入库"的
            #   空转在 mtime 上一直是绿的)。单位: 游标 rounds 单调递增 = 推进。
            # 2026-09-17: 标出**非当前阶段模式**的游标 (P2 改全目录口径后, sweep_cur:hot:both
            #   这类旧键永远不再更新) —— 否则"上次推进 1000 分钟前"看着像故障。
            _cur_mode = {4: ":posts", 5: ":both"}.get(pool.get("stage") or 0, "")
            # 当前阶段**实际在写**的那条 = 同模式里最新的那条 —— P2 改全目录口径后,
            # hot:both 与 all:both **同后缀**, 只按后缀标不出"哪条已弃用"。
            _live_cur = ""
            if _cur_mode:
                _cands = [(c.get("at_age_min", 10 ** 9), k)
                          for k, c in (pool.get("sweep_cursor") or {}).items()
                          if str(k).endswith(_cur_mode) and c.get("at_age_min", -1) >= 0]
                if _cands:
                    _live_cur = min(_cands)[1]
            for _ck, _cv in sorted((pool.get("sweep_cursor") or {}).items()):
                if not _cv.get("obs", True):
                    # 旧格式负载 (观测字段本轮才上线) —— 不能照直渲染成"0 sub / 0 条"
                    L.append("- 轮转游标 [%s]: 位置 %s | 观测字段未落盘"
                             " (旧格式负载 — 下一轮起有)"
                             % (_ck, (_cv.get("cur") or "(起点)")[:22]))
                    continue
                _ln = ("- 轮转游标 [%s]: 已完成 %s 遍 | 位置 %s | 上轮 %s sub / 入库 %s 条"
                       " | 上次推进 %s"
                       % (_ck, _cv.get("rounds", 0),
                          (_cv.get("cur") or "(起点)")[:22], _cv.get("subs_last", 0),
                          _cv.get("new_last", 0),
                          ("%s 分钟前" % _cv.get("at_age_min"))
                          if _cv.get("at_age_min", -1) >= 0 else "(未落盘)"))
                if _cv.get("fail"):
                    _ln += " | 待重试 %s" % _cv.get("fail")
                if _cur_mode and str(_ck) != _live_cur:
                    _ln += " | (非当前阶段在写的那条 — 存档, 不参与判活)"
                L.append(_ln)
            _up = pool.get("upstream") or {}
            if _up:
                _rt = _up.get("ratio")
                # 节奏档位显示**真实 --min-interval** (由看守自己写进日志, 见 ops_check 的解析):
                #   A2 之后最快档是 0.5s, 写死 "1.0s" 会骗人 (2026-09-17 owner 指出)。
                _iv = pool.get("rate_iv")
                L.append("- 上游错误 (接力日志尾部窗口): 请求 %s / 429 %s / 422 %s%s"
                         " | 取货节奏第 %s 档%s"
                         % (_up.get("req", 0), _up.get("e429", 0), _up.get("e422", 0),
                            (" (%.2f%%)" % (_rt * 100)) if _rt is not None else "",
                            pool.get("rate_step", 0),
                            (" (--min-interval %ss)" % _iv) if _iv else ""))
            if pool.get("c2_pending") is not None:
                # P3-c (2026-09-18): ETA = **净速率**口径 (跨接力循环实测的 subs/h) ——
                #   旧口径"近 1h 体检行数"是 C2 **连续跑**时的瞬时速率, 会把 ETA
                #   低估约 2 倍 (实测 16 批/循环、循环 3~5h、净 ~3,200-3,300 sub/h)。
                #   这里把旧口径作对照一起打出来, 让"改对了多少"一眼可见。
                L.append("- 进度: C2 待补 %s 行 (近 1h 体检 %s) ≈ %s 天 "
                         "[净速率 %s sub/h, 口径 %s%s] | 计划 %s sub"
                         % (pool.get("c2_pending"), pool.get("catalog_fetched_1h"),
                            pool.get("c2_eta_days"), pool.get("c2_net_rate"),
                            pool.get("c2_net_basis") or "default",
                            ("" if pool.get("c2_net_span_h") is None
                             else ", 跨 %.1fh" % pool.get("c2_net_span_h")),
                            pool.get("plan_subs")))
                if pool.get("c2_eta_days_cont") is not None:
                    _nx = ((pool.get("c2_eta_days") or 0)
                           / max(0.01, float(pool.get("c2_eta_days_cont") or 1)))
                    L.append("    · 对照: 旧「连续跑」口径 ≈ %s 天 (%.2f×净口径 —— "
                             "该口径随阶段抖动: C2 在跑时低估约 2 倍, 不在跑时严重高估)"
                             % (pool.get("c2_eta_days_cont"), _nx))
            # P3-a: C6 分带腿一行 (判级口径 + **阈值来源** + 收尾归因 + 零页/无新行归因)
            #   2026-09-19 (owner 批"修"): 判据换成"连续 N 遍零页推进 + 两时间戳都过窗",
            #   阈值由看守按循环时长推得 → **必须显示在报告里** (否则人无从核对判据本身)。
            if c6i:
                _c6lbl = {"all_tried": "一遍已喂完全部带 (有带连续多遍零页推进)",
                          "budget": "时间预算到点 (非完成)",
                          "rounds": "轮次上限 (非完成)",
                          "done": "正常完成 (各带本遍均已喂到)"}.get(
                              str(c6i.get("budget_hit_reason") or ""), "未归因")
                if c6i.get("stale_src") == "default":
                    _c6thr = "阈值 %sh (**兜底** — 看守未落节奏戳)" % c6i.get("stale_h")
                elif c6i.get("streak_col") is False:
                    _c6thr = ("阈值 %sh (**降级**: DB 缺 no_progress_passes 列, 只剩时间窗)"
                              % c6i.get("stale_h"))
                else:
                    _c6thr = ("连续 %s 遍零页推进 / 时间窗 %sh (循环 %sh 推得; 节奏戳 %sh 前)"
                              % (c6i.get("stale_passes"), c6i.get("stale_h"),
                                 c6i.get("cycle_h"), c6i.get("rhythm_age_h")))
                L.append("- C6 分带腿: 目录 %s 行 | 分带 %s 个 | 判级: %s | 上次收尾: %s%s"
                         % (c6i.get("rows", "?"), c6i.get("bands_total", "?"), _c6thr, _c6lbl,
                            ("" if c6i.get("budget_hit_age_h") is None
                             else " (%sh 前, %s 个带停滞)"
                                  % (c6i.get("budget_hit_age_h"),
                                     c6i.get("budget_hit_stale_bands")))))
                if c6i.get("bands_stale"):
                    L.append("    · 停滞的带 (%s 个): %s"
                             % (c6i.get("bands_stale_n"),
                                ", ".join(str(x) for x in c6i["bands_stale"][:6])))
                if (c6i.get("locked_refused") or c6i.get("no_new_rows")
                        or c6i.get("zero_pages_other")):
                    L.append("    · 本遍归因 (locked/观察戳): 上游拒绝 (upstream_refused, "
                             "页数==0) %s 个%s | 有页无新行 (健康, 已喂到) %s 个 | "
                             "零页但非上游拒绝 %s 个"
                             % (len(c6i.get("locked_refused") or []),
                                (" " + ", ".join(c6i["locked_refused"][:6]))
                                if c6i.get("locked_refused") else "",
                                c6i.get("no_new_rows"), c6i.get("zero_pages_other")))
                L.append("- 量纲: 计划内覆盖 %s/%s | 全表 %s 行 | 评论语料 %s sub"
                         % (pool.get("dims_covered_plan"), pool.get("plan_subs"),
                            pool.get("dims_covered_all"), pool.get("comment_subs")))
                if pool.get("b1_filled") or pool.get("b2a_skipped"):
                    L.append("- 省请求 (B1/B2-a, 上轮): 顺带回写量纲 %s 行 | 跳过 %s 个已覆盖缺口"
                             % (pool.get("b1_filled"), pool.get("b2a_skipped")))
            # 2026-09-18: 阶段6 (rules 补齐腿) 一行 —— 待补/覆盖/结构化落后/上次收尾。
            #   这四个数是 owner 要的"自动跟进的证据": 待补下降 = 在跑; 结构化落后不涨 =
            #   配对腿在跟; 戳不存在 = 上次跑完了(不是被预算截断)。
            if rli:
                _rsl = ("正常完成 (无截断戳)" if rli.get("stamp_age_h") is None
                        else "预算到点提前结束 (%sh 前, 剩 %s 行)"
                             % (rli.get("stamp_age_h"), rli.get("stamp_pending")))
                L.append("- rules 补齐腿 (阶段6): 待补 %s 行 | 已有 rules %s/%s (%s%%)"
                         " | 阴性缓存 %s 行 | 结构化待补 %s | 结构化落后取货 %s | 上次收尾: %s"
                         % (rli.get("pending", "?"), rli.get("with_rules", "?"),
                            rli.get("total", "?"), rli.get("coverage_pct", "?"),
                            rli.get("negative_cached", "?"), rli.get("struct_pending", "?"),
                            ("%sh" % rli.get("lag_h")) if rli.get("lag_h") is not None
                            else "(无 max(rules_analyzed_at))", _rsl))
                # 2026-09-18 任务A: scope 复核闸门 —— 落了 / 复核过 / keep / drop / 脏值。
                #   脏值必须显式显示 (它是唯一能发现"闸门失效"的信号); 表不存在时是 None
                #   (不是 0) —— 显示"未复核"而不是编一个零。
                if rli.get("scope_placed") is not None:
                    L.append("- scope 复核 (fail-closed): 已落 %s 行 | 复核表 %s 行 "
                             "(keep %s / drop %s) | 脏值残留 %s"
                             % (rli.get("scope_placed"),
                                rli.get("scope_reviewed") if rli.get("scope_reviewed") is not None
                                else "未复核",
                                rli.get("scope_keep"), rli.get("scope_drop"),
                                rli.get("scope_dirty") if rli.get("scope_dirty") is not None
                                else "未复核"))
            _ing = pool.get("ingest") or {}
            _parts = []
            for _tg in ("P1", "P2"):
                _v = _ing.get(_tg + "_round_new")
                if _v is not None:
                    _parts.append("%s 本轮入库 %s 条" % (_tg, _v))
            for _rn, _lbl in (("post_store", "帖"), ("comment_store", "评")):
                _v = _ing.get(_rn + "_new")
                if _v is not None:
                    _s = "%s +%s" % (_lbl, _v)
                    _ph = _ing.get(_rn + "_per_h")
                    if _ph is not None:
                        _s += " (%s/h)" % _ph
                    _parts.append(_s)
            if _parts:
                _gmin = _ing.get("gap_min")
                _line = "- 入库量: " + " | ".join(_parts)
                if isinstance(_gmin, int) and _gmin >= 0:
                    _line += " [窗口 %s 分钟]" % _gmin
                L.append(_line)
            if pool.get("relay_log_age_min") is not None:
                L.append(f"- 接力日志: {pool.get('relay_log_age_min')} 分钟前更新")
            for _ln in (pool.get("relay_last") or [])[-2:]:
                L.append(f"    · {_ln}")
            if pool.get("alert"):
                # 2026-09-17 (owner 指出): 原来硬编码 🔴 —— 与"异常汇总"里同一条的 🟡 自相矛盾
                #   (上游错误 0.1% 被画成 🔴)。现值取该段的**真实状态**, 两处一致。
                L.append("- %s %s" % (pool.get("status") or "🟡", pool.get("alert")))
    # 采集 / 养号 巡检 (2026-09-23)
    L.append("\n## 采集 / 养号巡检")
    if dn.get("err"):
        L.append(f"- ⚠️ {dn.get('err')}")
    else:
        _col = dn.get("collect") or {}
        L.append(f"- 采集: 1h 新评论 {_col.get('1h', '?')} | 24h {_col.get('24h', '?')}")
        _ar = dn.get("archive") or {}
        _slow = isinstance(_ar.get("sec"), (int, float)) and _ar["sec"] > 10
        L.append(f"- 档案探针: {'✅' if _ar.get('ok') else '🔴'} {_ar.get('probe_id', '?')}"
                 f" rows={_ar.get('rows', '?')} 耗时 {_ar.get('sec', '?')}s"
                 + ("  ← **偏慢**(>10s): 采集与复查会跟着慢" if _slow else ""))
        _ef = dn.get("warmup_effect") or {}
        L.append(f"- 养号台账: 已发 {_ef.get('logged', '?')} (带 id {_ef.get('with_id', '?')})"
                 f" | 存活 {_ef.get('alive', '?')} / 被删 {_ef.get('removed', '?')}"
                 f" / 未知 {_ef.get('unknown', '?')} | 累计赞 {_ef.get('score_sum', '?')}"
                 f" | 最近复查 {_ef.get('last_check', '?')}")
        _ta = dn.get("talent") or {}
        L.append(f"- 达人覆盖: {_ta.get('subs', '?')} 个养号社区 → **自家 {_ta.get('self', '?')}**"
                 f" / 兜底 {_ta.get('fallback', '?')} / 都没有 {_ta.get('none', '?')}")
        if dn.get("corpus"):
            L.append("- 养号语料: " + " | ".join(
                "%s %s" % (x.get("sub"), x.get("n")) for x in dn["corpus"][:6]))
        if _ta.get("detail"):
            L.append("- 明细: " + " | ".join(str(x) for x in _ta["detail"][:11]))
        _fr = dn.get("fresh") or {}
        if _fr:
            # 2026-09-24 二次修正: 报的是**判别式**结果 (交付时同 sub 有没有 ≤10 分钟的新帖可领),
            #   不是"有新鲜候选 + 交付都老" —— 后者实测踩中假红 (新鲜货是交付之后才入池的)。
            _fm = int(_fr.get("missed_fresh") or 0)
            L.append("- 新鲜层: 池内新鲜候选 %s/%s (未领) | 24h 交付 %s 条 (<=1h %s 条) | 交付帖龄中位 %s 小时"
                     " | 交付时曾有 <=10 分钟新帖 %s 次%s"
                     % (_fr.get("pool_fresh", "?"), _fr.get("pool_new", "?"),
                        _fr.get("delivered_24h", "?"), _fr.get("delivered_1h", "?"),
                        _fr.get("delivered_age_p50_h", "?"), _fm,
                        " ← 🟡 新鲜层没生效" if _fm else ""))
        _ko = dn.get("karma_obs") or {}
        if _ko:
            # 2026-09-24 §3.38: 只报 observed 机器快照 —— self 是用户自报, 他不来保存就不动, 不是故障。
            L.append("- Karma 观测: 有评论证据 %s 个账号 | 近 24h 快照 %s 个 | 累计 %s 个 | 最后 %s"
                     % (_ko.get("accounts", "?"), _ko.get("snapped_24h", "?"),
                        _ko.get("snapped_any", "?"), _ko.get("last_snap") or "—"))
        _ai = dn.get("advice_idx") or {}
        if _ai:
            _miss = [str(x) for x in (_ai.get("missing") or [])]
            L.append("- 建议索引: " + ("✅ author / parent_id 两条在位 (建议 0.2–0.6s)"
                     if _ai.get("ok") else
                     "🟡 缺 %s ← 一次建议会退化到 25–44s, 修: " % ", ".join(_miss)
                     + "python scripts/pg_add_comment_lookup_indexes.py --apply (§3.31)"))
    # SEO 一句话 (2026-09-23 owner 同意): 4 项可达 + sitemap 条数 + 两个关键内容判据 —— 让读者
    #   不必翻到 SEO 段就知道"爬虫视角"这一面有没有事。
    if _seo_view:
        _ok4 = sum(1 for _v in _seo_view.values()
                   if any(c == "200" for c in (_v.get("codes") or {}).values()))
        _smc = ((_seo_view.get("sitemap") or {}).get("ct") or {})
        _rbc = ((_seo_view.get("robots") or {}).get("ct") or {})
        _llc = ((_seo_view.get("llms") or {}).get("ct") or {})
        _tag = "✅" if _ok4 == 4 else ("🟡" if _ok4 else "🔴")
        L.append(f"- SEO 一句话: {_tag} 可达 {_ok4}/4 | sitemap {_smc.get('urls', '?')} 条"
                 f" | robots Sitemap={'✅' if _rbc.get('has_sitemap_ref') else '❌'}"
                 f" | llms mcp={'✅' if _llc.get('has_mcp') else '❌'}")
    for _lv, _txt in (dn.get("issues") or []):
        issues.append((_lv, "[采集/养号] " + str(_txt)))

    L.append("\n## 数据健康")
    for k, v in dt.items():
        L.append(f"- {k}: {v}")
    # 语料库健康 (post_store / comment_store) — 2026-09-13 新增
    if store:
        L.append("\n## 语料库健康 (post_store / comment_store) — 服务根基")
        if store.get("err"):
            L.append(f"- ⚠️ 读取失败: {store.get('err')}")
        else:
            # §3.42: 估算/抽样口径必须显式标出来 —— 估算值冒充精确值比不报更糟
            _pest = "≈" if store.get("post_store_est") else ""
            _sest = "≈" if store.get("comment_subs_est") else ""
            L.append(f"- post_store: {_pest}{store.get('post_rows','?')} 行"
                     f"{' (reltuples 估算)' if _pest else ''}"
                     f" | tsv NULL {store.get('post_tsv_null','?')}"
                     f" | 活元组 {store.get('post_live_tup','?')}"
                     f" / 死元组 {store.get('post_dead_tup','?')}")
            L.append(f"- comment_store: {store.get('comment_rows','?')} 行"
                     f" / {_sest}{store.get('comment_subs','?')} sub"
                     f"{' (pg_stats 估算)' if _sest else ''}"
                     f" | 最后写入 {store.get('comment_last_fetch','?')}"
                     f" ({store.get('comment_age_h','?')}h 前)")
            L.append(f"- 评论 24h 新增: {store.get('comment_new_24h','?')}"
                     f" | 命中水位非空 {store.get('comment_matched','?')}")
            # §3.42 后续: 每日腿算的**精确值** (带计算时刻; 过旧显式标注)
            if store.get("comment_rows_exact"):
                _stale = " ⚠️ 已 %sh 未更新" % store.get("store_metrics_age_h") \
                    if store.get("store_metrics_stale") else ""
                L.append(f"- 库存精确值 (每日腿 {store.get('store_metrics_at','?')} 计算{_stale}): "
                         f"comment {store.get('comment_rows_exact')} 行"
                         f" / {store.get('comment_subs_exact','?')} sub"
                         f" | post {store.get('post_rows_exact','?')} 行"
                         f" | created_utc=0 {store.get('comment_created_zero_pct_exact','?')}%")
            # P3-b (2026-09-18): 评论时间基准 —— created_utc=0 占比 (P2 读路径已统一
            #   兜底到 fetched_at; 回填是被动的, 占比降不下去 = 取货面还没覆盖到这些行)
            L.append(f"- 评论时间基准: created_utc=0 占 "
                     f"{store.get('comment_created_zero_pct','?')}% "
                     f"({store.get('comment_created_zero','?')}"
                     f"/{store.get('comment_created_total','?')})"
                     f"{' [1% 抽样]' if store.get('comment_created_zero_sampled') else ''}"
                     f" — P2 已统一兜底 (fetched_at), 回填被动收敛中")
            L.append(f"- 评论锚点: 陈旧 {store.get('anchor_stale','?')}"
                     f"/{store.get('anchor_total','?')}"
                     f" | 上次刷新 {store.get('comment_refresh_last','(无打点)')}")
            if store.get("comment_refresh_detail"):
                L.append(f"    · {store.get('comment_refresh_detail')}")
            L.append(f"- 锁/事务: 等锁 backend {store.get('lock_waiters','?')}"
                     f" | 最长事务 {store.get('longest_xact_s','?')}s")
            L.append(f"- post_store 统计: 上次 ANALYZE/vacuum 距今 "
                     f"{store.get('post_analyze_age_h','?')}h"
                     f" (清理收尾会 ANALYZE — 过旧即清理未跑)")
            # 2026-09-17 (owner "同意"): 保留/清理四判据的**明细**(判定在 ops_check,
            # 阈值口径见 scripts/ops/store_alerts.py)
            L.append(f"- 死元组: 帖 {store.get('post_dead_tup','?')}"
                     f" / 评 {store.get('comment_dead_tup','?')}"
                     f" | autovacuum worker {len(store.get('av_workers') or [])} 个")
            if store.get("ceiling_rows"):
                L.append(f"- 水位/政策天花板: 帖 {store.get('post_water_rows','?')}"
                         f" ({store.get('water_pct_post','?')}%)"
                         f" | 评 {store.get('comment_water_rows','?')}"
                         f" ({store.get('water_pct_comment','?')}%)"
                         f" | 天花板 {store.get('ceiling_rows')} 行"
                         f" (帽来源 {store.get('caps_src','?')})")
            _cd = store.get("cleanup_days") or []
            if _cd:
                L.append("- 清理删除量 (最近→最旧): "
                         + " / ".join("%s+%s" % (d.get("post", 0), d.get("comment", 0))
                                      for d in _cd[:5]))
            if store.get("over_window_sampled") is not None:
                L.append(f"- 抽样超窗未清: {store.get('over_window_sampled')} 行"
                         f" (样本 {store.get('over_window_subs','?')} 个最大 sub)")
        for _al in (store.get("alerts") or []):
            L.append(f"- {_al.get('level')} {_al.get('msg')}")
        # 2026-10-15: 信息项 (level="") 只在这里留痕, 不进上面的异常汇总
        for _m in (_store_info or []):
            L.append(f"- ℹ️ {_m}")
    # 2026-09-12 修复: 这里原来读一个**从未赋值**的局部变量 `ratio` → NameError,
    # 整份报告在渲染阶段就崩 (ops_check 的 word_queue failed 占比数据源已于
    # 2026-09-09「词搜腿退役」时移除, 这行是残留)。改成可选读取: 字段在就渲染,
    # 不在就跳过 —— 既不炸, 也不会在字段回归时漏掉。
    _wr = (dt.get("word_failed_ratio") if isinstance(dt, dict) else None)
    if _wr:
        L.append(f"- 活跃词 failed 占比: {float(_wr):.0%}")
    L.append("\n## 邮件注册链路")
    L.append(f"- SMTP 配置: {'✅' if int(mail.get('env_ok', 0) or 0) >= 3 else '🔴'} / "
             f"Proxy: {'✅' if mail.get('proxy_ok') else '🔴'}")
    L.append(f"- 24h 发送失败: {mail.get('send_fail_24h')}")
    L.append(f"- 最近验证码: {mail.get('last_verify') or '-'}")
    # 4.4 营销系统 (mkt_check — 2026-08-31 — 10 项)
    L.append("\n## 营销系统")
    L.append(f"- 状态: {dm.get('status', '?')} | 控制台: {'✅' if dm.get('ops_ok') else '🔴'} | "
             f"fetch 心跳: {'✅' if dm.get('fetch_heartbeat') else '🔴'}")
    L.append(f"- C1 主调度今日: {_mk_flow(dm.get('flow_today'))} | "
             f"B4 订阅器今日: {_mk_flow(dm.get('b4_today'))} | "
             f"builder 本周: {'✅' if dm.get('builder_week') else '🟡'}")
    L.append(f"- 发送失败 24h: {_mk_n(dm.get('send_fail_24h'))} | 审批积压: "
             f"{dm.get('backlog_n', 0)} 封最长 {dm.get('backlog_oldest_days', 0)} 天 | "
             f"周配额: {dm.get('week_sent', 0)}/5")
    L.append(f"- 订阅池: active {dm.get('subs_active', '-')} | comp 余量 "
             f"{_mk_n(dm.get('comp_quota_left'))}/10 | 知识库本周 +{_mk_n(dm.get('kb_new_week'))} "
             f"(上周 +{_mk_n(dm.get('kb_new_prev'))})")
    _tk = dm.get('subs_by_track') or {}
    L.append(f"- 全链节点: 案例库 {dm.get('casebase_n', '-')} | 轨道 cold "
             f"{_tk.get('cold', 'N/A')}/hot {_tk.get('hot', 'N/A')}/comp {_tk.get('comp', 'N/A')}"
             f" | sent 未评 {_mk_n(dm.get('sent_stuck'))} | 草稿 "
             f"{(dm.get('chain') or {}).get('draft', 'N/A')}/审批 "
             f"{(dm.get('chain') or {}).get('approved', 'N/A')}/发送 "
             f"{(dm.get('chain') or {}).get('sent_emails', 'N/A')}")
    # P3 卫生 (2026-09-03): 补 mkt_check 15/16/17 统计行 (原只进 issues —
    # 正常态无告警时这些链路健康度不可见)
    _js = dm.get('judge_sync') or {}
    L.append(f"- 判真同步今日: claimed {_mk_n(_js.get('claimed'))} / "
             f"stored {_mk_n(_js.get('stored'))} / closed {_mk_n(_js.get('closed'))}"
             + (f" | 失败订阅 {_js.get('err_subs', 0)}" if _js.get('err_subs') else ""))
    _pr = dm.get('pool_replenish')
    L.append(f"- 池补给 (stage_6): " +
             (f"code {_pr.get('code')} {str(_pr.get('tail', ''))[:60]}"
              if isinstance(_pr, dict) else "今日未记录"))
    L.append(f"- 定价 24h: diff {_mk_n(dm.get('pricing_diff_24h'))} / "
             f"fail {_mk_n(dm.get('pricing_fail_24h'))} | 退信 24h: "
             f"{_mk_n(dm.get('bounce_24h'))} 封"
             f" (地址 {_mk_n(dm.get('bounce_addr_24h'))})")

    # 4.5 站点健康 (2026-08-31 首页覆盖事故防复发 — #13 site 完整性)
    site = d.get("site", {})
    if str(site.get("status")) != "✅":
        issues.append(("🔴", "站点页面完整性异常: " + str(site.get("issues") or site.get("err") or "")[:60]))
    L.append("\n## 站点健康")
    L.append(f"- 首页 title: {site.get('home_title') or '-'} "
             f"({'✅' if str(site.get('status')) == '✅' else '🔴 ' + str(site.get('issues') or '')[:60]})")
    # 国内支付/邮件机 (2026-09-15)
    L.append("\n## 国内支付/邮件机 (111.230.197.4)")
    if dd.get("err"):
        _dlvl2 = "🔴" if dd.get("status") == "🔴" else "🟡"
        L.append(f"- {_dlvl2} {dd['err']}")
    else:
        _dsv = dd.get("svc") or {}
        _dparts = []
        for _k, _v in _dsv.items():
            _dparts.append(_k + ("✅" if _v.get("active") == "active" else "🔴")
                           + ("" if _v.get("enabled") == "enabled" else "(未 enable)"))
        L.append("- 服务: " + " ".join(_dparts))
        _dpo = dd.get("ports") or {}
        L.append("- 端口: " + " ".join(_k + ":" + str(_v) for _k, _v in _dpo.items()))
        _drs = dd.get("res") or {}
        L.append(f"- 磁盘 {_drs.get('disk_pct')}% (剩 {_drs.get('disk_free_gb')}G)"
                 f" / 内存可用 {_drs.get('mem_avail_mb')}MB")
        L.append(f"- 近 24h 错误行: {dd.get('err_24h')}")
        L.append(f"- reconcile.log: {dd.get('reconcile_log_bytes')}B"
                 f" ({dd.get('reconcile_log_age_h')}h 前)")
        # 2026-10-15: 「国内视角」外网可达性 —— 业务机/运维机都在海外, 看不到国内用户的真实链路。
        _dr = dd.get("reach") or {}
        if _dr:
            _rr = []
            for _k, _v in _dr.items():
                _rr.append("%s %s%% (p50 %ss)" % (_k, _v.get("rate_pct"), _v.get("p50_ttfb")))
            L.append("- 国内可达性(本机→): " + " | ".join(_rr))
        for _it in (dd.get("issues") or []):
            L.append(f"  - 🟡 {_it}")

    L.append("\n## 付款链路")
    for name, code in pay.items():
        # P3 (2026-09-03): 探测服务根 404 = 可达 (无根路由) — 非故障 —
        # 仅 'down' (curl 000/超时) 标 🔴
        if code == "down":
            L.append(f"- {name}: 🔴 down (不可达)")
        else:
            L.append(f"- {name}: HTTP {code}")
    L.append("\n## 业务运营 (获客/收入/扣费)")
    biz = d.get("biz", {}) or {}
    if biz:
        tiers = biz.get("tiers") or {}
        tier_str = " ".join(f"{k}={v}" for k, v in tiers.items())
        L.append(f"- 用户: {biz.get('users_total')} 注册客户 (今日 +{biz.get('users_today', 0)}) "
                 f"| 付费 {biz.get('paid_customers', 0)} | tiers: {tier_str or '-'} "
                 f"| 内部 {biz.get('users_internal', '?')}/测试 {biz.get('users_test', '?')}")
        L.append(f"- 验证码: 今日 {biz.get('verify_today', 0)} 发 / {biz.get('verify_ok_today', 0)} 验证成功")
        L.append(f"- 充值: 今日 ${biz.get('credit_today_usd', 0)} ({biz.get('credit_today_n', 0)} 笔) | 累计 ${biz.get('credit_total_usd', 0)}")
        L.append(f"- 订阅: active {biz.get('subs_active', 0)} | 扣费线索今日 {biz.get('delivered_today', '?')}")
        L.append(f"- 付费事件: {biz.get('creem_events', '?')} 条 / 未处理 {biz.get('creem_unhandled', '?')} 条")
    L.append("\n## SEO/GEO (每日基础)")
    seo = d.get("seo", {}) or {}
    if seo.get("visits_blog_today") or seo.get("crawlers"):
        L.append(f"- 博客访问 {seo.get('visits_blog_today','?')} | 爬虫: " +
                 ("; ".join(f"{k}={v}" for k, v in (seo.get("crawlers") or {}).items()) if seo.get("crawlers") else "无"))
    if _seo_view:
        _reach = sum(1 for v in _seo_view.values() if any(c == "200" for c in (v.get("codes") or {}).values()))
        L.append(f"- 观测点: 业务机(走 CF 回环) / 源站(127.0.0.1) / 运维机(独立出口) — 可达 {_reach}/4")
        for name, _pth, _kd in SEO_URLS:
            v = _seo_view.get(name) or {}
            cs = v.get("codes") or {}
            _any = any(c == "200" for c in cs.values())
            mark = "✅" if _any else "🔴"
            if _any and any(c != "200" for c in cs.values()):
                mark = "🟡"
            extra, ct = "", (v.get("ct") or {})
            if ct:
                if _kd == "robots":
                    extra = f" sitemap_ref={'✅' if ct.get('has_sitemap_ref') else '❌'}"
                elif _kd == "sitemap":
                    extra = f" urls={ct.get('urls', 0)}"
                elif _kd == "llms":
                    extra = f" mcp={'✅' if ct.get('has_mcp') else '❌'}"
                extra += f" [内容取自{v.get('ct_src') or '?'}]"
            L.append(f"- {mark} {name}: 业务机={cs.get('业务机')} 源站={cs.get('源站')} "
                     f"运维机={cs.get('运维机')}{extra}")
    cost = d.get("cost", {})
    if cost:
        # 2026-08-28: 缓存降本观察 (ops_check 提供 cache_hit_rate/yuan_real)
        _hr = cost.get('cache_hit_rate') or 0
        _real = cost.get('yuan_real')
        _cache = ""
        if _hr:
            _save = round((cost.get('yuan', 0) or 0) - (_real or 0), 2)
            _cache = f" | 缓存命中 {_hr}% (实际 ¥{_real}, 省 ¥{_save})"
        L.append(f"\n## LLM 成本: ¥{cost.get('yuan', 0)} 今日 ({cost.get('n', 0)} 次调用){_cache}")
    else:
        L.append("\n## LLM 成本: 读取失败")
    L.append(f"## 系统资源: 磁盘 {res.get('disk_pct', '?')} / 内存 {res.get('mem', '?')}")
    # 6b. 运维机自身 (2026-09-12)
    if sr.get("err"):
        L.append(f"## 运维机自身: 🔴 自查失败 {sr['err']}")
    else:
        _sr = (f"磁盘 {sr['pct']}% (剩 {sr['free_gb']}G/{sr['total_gb']}G)"
               f" | 备份 {sr.get('backup_gb', '?')}G/{sr.get('snapshots', '?')} 份快照")
        if sr.get("newest_dump"):
            _sr += (f" | 最新 dump {sr['newest_dump']} ({sr['newest_dump_mb']}M, "
                    f"{sr['dump_age_h']}h 前)")
        L.append(f"## 运维机自身: {_sr}")
        # 2026-09-17 备份分层明细 (元数据每日 / 语料全量每周) —— 只报数, 判据在 issues 里
        _meta = sr.get("meta_last_age_h")
        _full = sr.get("full_last_age_d")
        if sr.get("producer_status"):
            L.append("- 备份生产者 (业务机 cron 03:00): status=%s stage=%s rc=%s ts=%s"
                     % (sr.get("producer_status"), sr.get("producer_stage", "?"),
                        sr.get("producer_rc", "?"), sr.get("producer_ts", "?")))
        L.append("- 备份分层: 元数据 "
                 + (f"{sr.get('latest_meta_mb', '?')}M / {_meta}h 前 / {sr.get('meta_count', '?')} 份"
                    if _meta is not None else "**缺失**")
                 + " | 语料全量 "
                 + (f"{sr.get('latest_full_mb', '?')}M / {_full} 天前 / {sr.get('full_count', '?')} 份"
                    if _full is not None else "**尚无** (周备未跑)")
                 + f" | 目录 {sr.get('backup_gb', '?')}G")
    # 8.5 爬虫抓取观察 (2026-08-28 GSC 验证后 — Google/AI 爬虫监控)
    cr = d.get("crawl", {}) or {}
    if cr and not cr.get("err"):
        _parts = []
        for _k in ("google", "gptbot", "bing", "claude", "perplexity", "bytespider"):
            _v = cr.get(_k) or {}
            if _v.get("n24h"):
                _parts.append(f"{_k}={_v['n24h']}(最近{_v.get('last', '?')})")
        L.append(f"## 爬虫抓取 24h: " + (" | ".join(_parts) if _parts else "无爬虫记录"))
    # 8.6 文章爬虫表现 (2026-09-01 — 文章生命周期③a — nginx 日志文章级)
    bp = d.get("blog_perf", {}) or {}
    if bp and not bp.get("err"):
        _bp_parts = [f"{_s} {_v['n24h']}次" for _s, _v in list(bp.items())[:6]]
        L.append(f"## 文章爬虫抓取 24h: " + (" | ".join(_bp_parts) if _bp_parts else "无"))
    # 8.7b PG 连接巡检 (#601 P1-④)
    pgc = d.get("pg_conn", {}) or {}
    if pgc and not pgc.get("err"):
        _w = "🔴" if pgc.get("warn") else "✅"
        L.append(f"## PG 活动连接: {_w} {pgc.get('n', '?')}/40"
                 + (" (池接近满 — 检查 desc-fetch 泄漏)" if pgc.get("warn") else ""))
    # 8.7 sitekw 效果回读 (#28 — 2026-09-01 — B5 效果反馈环)
    sk = d.get("sitekw_effect", {}) or {}
    if sk.get("has_baseline"):
        _bp = sk.get("base_pages", {})
        _cp = sk.get("cur_pages", {})
        _chg = []
        for _k in ("home", "llms", "pricing", "about"):
            _b = _bp.get(_k, 0); _c = _cp.get(_k, 0)
            _arrow = "↑" if _c > _b else ("↓" if _c < _b else "=")
            _chg.append(f"{_k} {_b}→{_c}{_arrow}")
        L.append(f"## sitekw 效果 (应用 {sk.get('applied_at','?')[:16]} 基线): "
                 + "; ".join(_chg) + f" (引用词 {sk.get('refs_n',0)})")
    # 9. 优化流程深度 (2026-08-23)
    L.append("\n## 优化流程")
    opt = d.get("opt", {}) or {}
    if opt.get("err"):
        L.append(f"- 🔴 检查失败: {opt['err']}")
    else:
        L.append(f"- 今日优化 {opt.get('today', 0)} 次" +
                 (f" (guard 触发 {opt.get('fail_candidates',0)} 轮)" if opt.get('today') else ""))
        det = opt.get("detail") or []
        for x in det[-6:]:
            L.append(f"  - {x}")
        # 2026-09-15: "饿死订阅"一行已删 —— 那是"服务端负责交付到每个订阅"
        # 时代的判据; 现在服务端仅数据供应、agent/APP 端直接取用, 该判据失效
        # (见 ops_check.py 同处注释)。供应侧健康看 §14b(catalog_c6) 与 data 段。
        ev = opt.get("events") or {}
        if ev:
            L.append(f"- 事件历史: 成功 {ev.get('optimized',0)} / 失败 {ev.get('failed',0)} / 跳过 {ev.get('skipped',0)}")
        for x in opt.get("ev_fail", []):
            L.append(f"  - 🔴 {x}")

    # 10. 订阅交付达标深度 (2026-08-23)
    L.append("\n## 订阅交付达标")
    subs = d.get("subs", {}) or {}
    if subs.get("err"):
        L.append(f"- 🔴 检查失败: {subs['err']}")
    else:
        L.append(f"- active {subs.get('active', 0)} | 本月交付 {subs.get('delivered_month',0)} | 今日 {subs.get('delivered_24h',0)}")
        for x in subs.get("per_sub", []):
            L.append(f"  - {x}")
        abn = subs.get("abnormal") or []
        flag = "🔴" if abn else "✅"
        L.append(f"- {flag} 未达标 {len(abn)} 个: " + ("; ".join(abn) if abn else "(无)"))

    # 部署漂移 (正向 §13 内容 md5 / 反向 §15 存在性) —— 2026-09-19: 反向那条必须
    # 也渲染出来, 否则就是"ops_check 采了、报告里没有" = 采了没人看 (本仓库反复
    # 出现的一类事故)。白名单只影响报不报, 这里仍把放过条数打出来 (保持显式)。
    _sdd = d.get("script_drift", {}) or {}
    _rv = d.get("reverse_drift", {}) or {}
    L.append("\n## 部署漂移 (仓库 ↔ 业务机)")
    if _sdd.get("err"):
        L.append("- 🟡 正向 (内容 md5, §13): 读取失败 " + str(_sdd.get("err"))[:60])
    else:
        L.append("- 正向 (内容 md5, §13): 比对 %s 条 — 漂移 %s / 缺失 %s"
                 % (_sdd.get("checked"), len(_sdd.get("drift") or []),
                    len(_sdd.get("missing") or [])))
        for _p in (_sdd.get("drift") or [])[:4]:
            L.append("  - 🔴 " + str(_p) + " (线上 ≠ 仓库)")
    if _rv.get("err"):
        L.append("- 🟡 反向 (线上有 / 仓库无, §15): 读取失败 " + str(_rv.get("err"))[:60])
    elif not _rv.get("expect_n"):
        L.append("- 🟡 反向 (线上有 / 仓库无, §15): **未生效** — "
                 + str(_rv.get("alert") or "业务机清单缺 expect 段"))
    else:
        _rmark = "🟡" if _rv.get("extra_n") else "✅"
        L.append("- %s 反向 (线上有 / 仓库无, §15): 扫描 %s 个文件 | 期望 %s | "
                 "野文件 %s | 白名单放过 %s"
                 % (_rmark, _rv.get("scanned"), _rv.get("expect_n"),
                    _rv.get("extra_n"), _rv.get("allowed_n")))
        for _p in (_rv.get("extra") or []):
            L.append("  - 🟡 " + str(_p) + " (线上有 / 仓库无)")
    L.append("\n## 异常汇总")
    L += [f"- {lvl} {item}" for lvl, item in issues] or ["(无)"]
    body = "\n".join(L)

    Path(REPORT_DIR).mkdir(parents=True, exist_ok=True)
    Path(f"{REPORT_DIR}/health-{ts_file}.md").write_text(body, encoding="utf-8")
    print(body)
    if not quiet:
        ok = send_mail(f"[vibedollar巡检] {ts} {status}", body, env)
        print("[mail]", "sent ✅" if ok else "FAIL ❌")
    return 0


if __name__ == "__main__":
    sys.exit(main())
