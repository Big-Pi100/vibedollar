#!/bin/bash
# C2 → P1 → P2 无人值守接力 (owner 2026-09-12 定调「C2 跑完后自动接上 P1 和 P2」)
#
#   阶段1: 等 C2 体量回填 (P0) 跑完 —— fetched=1 覆盖 27,637 全部
#   阶段2: P1 浅池达标 —— 分档封顶 (posts_90d 为目标, 100k+/20k+/其余 → 800/1500/3000)
#   阶段3: P2 深池 —— 清单引用/近 7 天交付的 hot sub: 3000 帖 + 3000 评论双通道
#
# 每轮 --apply --max-requests 1500 --min-interval 2.5 (≈1,400 请求/小时; tick 另占 ~212/h);
# 撞 429 (退出码 3) → 冷却 20 分钟重试; 缺口即游标, 反复调用自动续跑。
# 日志: /opt/vibedollar/_pool_phase.log
set -u
cd /opt/vibedollar
set -a; . /opt/vibedollar/.env; set +a
export VIBEDOLLAR_DB_MODE=postgres
LOG=/opt/vibedollar/_pool_phase.log
PY=/opt/vibedollar/venv/bin/python

log() { echo "[$(date '+%F %T')] $*" >> "$LOG"; }

plan_left() {
  sudo -u postgres psql -d vibedollar -tAc \
    "SELECT count(1) FROM sub_catalog WHERE COALESCE(fetched,0)=0" 2>/dev/null | tr -d ' '
}

wait_c2() {
  log "阶段1: 等 C2 (P0 体量回填) 跑完"
  local i left
  for i in $(seq 1 2880); do          # 10s 粒度 × 2880 ≈ 8 小时轮询窗口, 之后继续
    left=$(plan_left)
    if [ "${left:-1}" = "0" ]; then
      if pgrep -f 'scripts.backfill_sub_catalog' >/dev/null; then
        log "剩余=0 但回填进程仍在, 等它收尾"
      else
        log "C2 完成 (fetched 全覆盖)"
        return 0
      fi
    fi
    sleep 600                          # 每 10 分钟看一次
  done
  log "阶段1 轮询窗口结束 (剩余 $(plan_left)), 继续接力"
  return 0
}

run_until_done() {                     # $1=标签, 其余=模式参数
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

log "=== 接力看守启动 (pid $$) ==="
wait_c2
log "阶段2: P1 浅池达标 (分档封顶)"
run_until_done P1
log "阶段3: P2 深池 (hot: 3000 帖 + 3000 评论)"
run_until_done P2 --tier hot --cap-hot 3000 --both
log "=== 接力全部完成 ==="
