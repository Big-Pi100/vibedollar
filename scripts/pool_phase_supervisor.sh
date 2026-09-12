#!/bin/bash
# C2 → C6 → C2' → P1 → P2 无人值守接力 (owner 2026-09-12 定调)
#
#   阶段1: 等 C2 体量回填 (P0) 跑完 —— fetched=1 覆盖 27,637 全部
#   阶段2: C6 小 sub 区间补全 —— 枚举 500–5,000 订阅的 sub 入目录 (长尾;
#          owner 定调: 只做区间枚举, 不做语料提及/关键词通道 —— 枚举是超集)
#   阶段3: C2' 新行体检 —— **重跑同一支 C2 脚本**: 它的选择条件就是 fetched=0,
#          所以 C6 刚写入的行会被自动接手 (无需新脚本), 得到 posts_90d + 最新 100 帖
#   阶段4: P1 浅池达标 (分档封顶)
#   阶段5: P2 深池 (hot: 3000 帖 + 3000 评论)
#
# 速率: C2/C2' 与取货脚本按 --min-interval 塑形 (≈1,200–1,400 请求/小时), tick 另占 ~212/h。
# 撞 429: C2 由自身看守退避; 取货脚本退出码 3 → 本看守冷却 20 分钟重试。
# 日志: /opt/vibedollar/_pool_phase.log
set -u
cd /opt/vibedollar
set -a; . /opt/vibedollar/.env; set +a
export VIBEDOLLAR_DB_MODE=postgres
LOG=/opt/vibedollar/_pool_phase.log
PY=/opt/vibedollar/venv/bin/python
C6_CURSOR=/opt/vibedollar/_sub_catalog_c6.cursor

log() { echo "[$(date '+%F %T')] $*" >> "$LOG"; }
psql_t() { sudo -u postgres psql -d vibedollar -tAc "$1" 2>/dev/null | tr -d ' '; }

plan_left() { psql_t "SELECT count(1) FROM sub_catalog WHERE COALESCE(fetched,0)=0"; }
catalog_n() { psql_t "SELECT count(1) FROM sub_catalog"; }

c2_alive() {
  # 回填子进程在跑 → 是; 或者旧的 nohup 看守还在 (它会在 429 冷却后自己起下一轮)
  # → 也算"有人负责", 否则接力会在冷却间隙误判"没人跑"而并跑第二个回填 (双倍请求)。
  # 用 ps -o args= 精确比对, 避免 pgrep -f 匹配到命令行里提到该名字的 shell。
  pgrep -f 'scripts.backfill_sub_catalog' >/dev/null && return 0
  local p a
  for p in $(pgrep -f '_c2_supervisor' 2>/dev/null); do
    a=$(ps -o args= -p "$p" 2>/dev/null || true)
    case "$a" in
      "bash /opt/vibedollar/_c2_supervisor2.sh"|"bash /opt/vibedollar/_c2_supervisor.sh")
        return 0 ;;
    esac
  done
  return 1
}

# ── 停滞自告警 (2026-09-12) ───────────────────────────────────────────
# 巡检在运维机侧 (ops/inspect.py → ops_check.py), 它的副本更新与否不由本机决定;
# 所以这里再自带一条**兜底告警**: C2 还有剩余但 >2 小时零进展 → 邮件告警,
# 每 6 小时最多一次 (状态文件 _pool_alert.stamp)。告警通道 = 既有 mailer。
ALERT_STAMP=/opt/vibedollar/_pool_alert.stamp
alert_stalled() {                      # $1=停滞分钟数 $2=剩余
  local now last=0
  now=$(date +%s)
  [ -f "$ALERT_STAMP" ] && last=$(cat "$ALERT_STAMP" 2>/dev/null || echo 0)
  if [ $((now - last)) -lt 21600 ]; then
    return 0                            # 6 小时内已告警过
  fi
  echo "$now" > "$ALERT_STAMP"
  $PY - <<PY >> "$LOG" 2>&1
import os
os.chdir("/opt/vibedollar")
try:
    from mailer import send_mail
    send_mail("690861018@qq.com",
              "[vibedollar] ⚠️ 语料接力停滞 (C2 剩余 $2)",
              "C2 目录体量回填已 $1 分钟无进展, 剩余 $2 个 sub 待体检。\n"
              "接力看守仍在运行 (systemd pool-phase), 可能是限流长冷却或卡在某个桶。\n"
              "排查: tail -50 /opt/vibedollar/_pool_phase.log;"
              " systemctl status pool-phase; journalctl -u v3-backend | grep 429 | tail")
    print(f"[$(date '+%F %T')] 停滞告警已发送 ($1 分钟无进展, 剩余 $2)")
except Exception as e:
    print(f"[$(date '+%F %T')] 停滞告警发送失败: {str(e)[:80]}")
PY
}

check_stall() {                        # 在阶段1 每轮循环里调用
  local last_ts stale_min left
  left=$(plan_left)
  [ "${left:-0}" = "0" ] && return 0
  last_ts=$(psql_t "SELECT COALESCE(max(updated_at),'') FROM sub_catalog WHERE COALESCE(fetched,0)=1")
  [ -z "$last_ts" ] && return 0
  stale_min=$(( ($(date +%s) - $(date -d "$last_ts" +%s 2>/dev/null || echo 0)) / 60 ))
  if [ "$stale_min" -gt 120 ] 2>/dev/null; then
    log "⚠️ C2 停滞 $stale_min 分钟 (剩余 $left) — 触发自告警"
    alert_stalled "$stale_min" "$left"
  fi
}

wait_c2() {
  # 阶段1 (2026-09-12 systemd 化): 不再是"傻等外部 C2 看守", 而是
  #   · 还有剩余且**有**回填进程在跑 → 等 (别抢同一份额度);
  #   · 还有剩余但**没有**进程在跑 (机器重启/看守被杀) → **本看守接手跑一轮**。
  # 这样整条 C2→C6→C2'→P1→P2 只由一个 systemd 服务托管, 重启后自动续跑
  # (断点 = 数据库里的 fetched/posts_90d 状态, 天然幂等)。
  log "阶段1: C2 (P0 体量回填)"
  local i left rc
  for i in $(seq 1 2880); do
    left=$(plan_left)
    if [ "${left:-1}" = "0" ]; then
      if c2_alive; then
        log "剩余=0 但回填进程仍在收尾, 等它退出"
        sleep 120
        continue
      fi
      log "C2 完成 (fetched 全覆盖 $(catalog_n) 行)"
      return 0
    fi
    if c2_alive; then
      check_stall                     # 停滞兜底告警 (有进展则内部自判不告警)
      sleep 600
      continue
    fi
    log "C2 无进程在跑 (剩余 $left) → 接力接手本轮"
    $PY -u -m scripts.backfill_sub_catalog --bucket all --max-requests 1000 \
        --min-interval 2.5 >> "$LOG" 2>&1
    rc=$?
    if [ "$rc" = "3" ]; then
      log "C2 撞 429 (剩余 $(plan_left)) → 冷却 20 分钟"
      sleep 1200
    else
      sleep 5
    fi
  done
  log "阶段1 轮询窗口结束 (剩余 $(plan_left)), 继续接力"
  return 0
}

c6_enumerate() {
  log "阶段2: C6 小 sub 区间补全 (500–5,000 订阅) —— 目录当前 $(catalog_n) 行"
  local i before after
  for i in $(seq 1 40); do
    before=$(catalog_n)
    $PY -u -m scripts.sub_catalog --scan --min 500 --max 5000 \
        --pages 400 --interval 3.0 --cursor-file "$C6_CURSOR" >> "$LOG" 2>&1
    after=$(catalog_n)
    if tail -40 "$LOG" | grep -q '枚举到末尾'; then
      log "C6 枚举到末尾 (目录 $before → $after 行)"
      # 2026-09-12: 枚举完顺手本地重跑标注 (名+简介 → topic_kw/score; 零 API 请求,
      # 幂等) —— 新收录的长尾小 sub 只有被标注了才"可挑"
      $PY -u -m scripts.sub_catalog --reannotate >> "$LOG" 2>&1
      log "C6 标注重跑完成 (见日志上一行统计)"
      return 0
    fi
    log "C6 轮次 $i 未到末尾 (目录 $before → $after, 游标 $(cat "$C6_CURSOR" 2>/dev/null)), 10s 后续跑"
    sleep 10
  done
  log "C6 达到轮次上限 (目录 $(catalog_n) 行), 转下一阶段"
  return 0
}

c2_rerun() {
  log "阶段3: C2' 新收录行体检 (待体检 $(plan_left) 个)"
  local i left rc
  for i in $(seq 1 400); do
    left=$(plan_left)
    if [ "${left:-1}" = "0" ]; then
      log "C2' 完成 (全部 fetched)"
      return 0
    fi
    $PY -u -m scripts.backfill_sub_catalog --bucket all --max-requests 1000 \
        --min-interval 2.5 >> "$LOG" 2>&1
    rc=$?
    left=$(plan_left)
    if [ "$rc" = "3" ]; then
      log "C2' 撞 429 (剩余 $left) → 冷却 20 分钟"
      sleep 1200
    else
      log "C2' 轮次 $i 结束 rc=$rc (剩余 $left)"
      sleep 10
    fi
  done
  log "C2' 达到轮次上限 (剩余 $(plan_left))"
  return 0
}

run_until_done() {                     # $1=标签, 其余=取货脚本参数
  local tag="$1"; shift
  local i rc tmp
  tmp=/tmp/_phase_${tag}.out
  for i in $(seq 1 400); do
    $PY -u -m scripts.shallow_pool_sweep --apply --max-requests 1500 \
        --min-interval 2.5 "$@" > "$tmp" 2>&1
    rc=$?
    cat "$tmp" >> "$LOG"
    if grep -q '待补 sub=0' "$tmp"; then
      log "$tag 完成 (无缺口)"
      return 0
    fi
    if [ "$rc" = "3" ]; then
      log "$tag 撞 429 → 冷却 20 分钟 (轮次 $i)"
      sleep 1200
    else
      log "$tag 轮次 $i 结束 rc=$rc, 10s 后继续"
      sleep 10
    fi
  done
  log "$tag 达到轮次上限, 接力停止"
  return 1
}

log "=== 接力看守启动 (pid $$) · 阶段: C2 → C6 → C2' → P1 → P2 ==="
wait_c2
c6_enumerate
c2_rerun
log "阶段4: P1 浅池达标 (分档封顶)"
run_until_done P1
log "阶段5: P2 深池 (hot: 3000 帖 + 3000 评论)"
run_until_done P2 --tier hot --cap-hot 3000 --both
log "=== 接力全部完成 (目录 $(catalog_n) 行) ==="
