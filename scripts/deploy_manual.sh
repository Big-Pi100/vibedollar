#!/usr/bin/env bash
# 手动部署（GitHub Actions 停摆期间的替代路径）
#
# 背景：2026-10-19 起 GitHub Actions 因账单问题不启动（"recent account payments have failed"），
#   deploy.yml / secret-scan 都是 4 秒 failure。仓库有核心资产（keyword_expander / signal_lexicon /
#   计费阈值），**不能为了跑 CI 临时公开**，所以走手动。
#
# 用法：
#   bash scripts/deploy_manual.sh check      # 只看漂移，不动线上
#   bash scripts/deploy_manual.sh backend    # 部署所有漂移的 .py + 刷新 systemd 清单
#   bash scripts/deploy_manual.sh frontend   # 部署 site/js/app.js + site/*.html + bump ?v=
#   bash scripts/deploy_manual.sh skill      # 部署 publish/vibedollar-skill 的 SKILL*.md
#   bash scripts/deploy_manual.sh all        # backend + frontend + skill
#
# 前置：
#   - SSH 别名 vibedollar（~/.ssh/config，直连 43.160.214.151）
#   - 业务机 sudo 免密（部署脚本一直在用）
#
# 收尾自检（每次部署后必看）：
#   - backend: 自证输出「漂移 0」，且 8769 只有一个监听进程
#   - frontend: curl 公网拿到新 ?v= 且内容含本次改动
#   - 全部完成后跑 test_doc_contract_guards（工具面/资产版本守卫）

set -uo pipefail
cd "$(dirname "$0")/.." || exit 1

MODE="${1:-check}"
PY=/e/vibedollar/venv/bin/python
[ -x "$PY" ] || PY=python

say() { printf '\n\033[1m== %s ==\033[0m\n' "$*"; }

check_drift() {
  say "检查 .py 漂移（98 个受管文件）"
  python scripts/deploy_python.py --check-only 2>&1 | grep -E "比对|漂移|缺失" | tail -3
}

deploy_backend() {
  say "部署漂移的 .py"
  # --check-only 的漂移清单 → 交给 deploy_python 逐个部署（它自己会 LF 归一 + 刷新清单 + 自证）
  local drifted
  drifted=$(python scripts/deploy_python.py --check-only 2>&1 \
            | grep "🔴 漂移:" | sed 's/.*漂移: *//' | tr -d '\r')
  if [ -z "$drifted" ]; then
    echo "  无漂移，跳过"
    return 0
  fi
  echo "  待部署: $drifted"
  # shellcheck disable=SC2086
  python scripts/deploy_python.py $drifted 2>&1 | tail -14
}

deploy_frontend() {
  say "部署前端（全部 site/*.html + site/js/*.js）"
  # ⚠️ 2026-10-21 教训：原来只传 app.js / app.html / account.html 三个文件。
  #   改了 index / pricing / about / terms / privacy / 404 之后，脚本照样打印"部署成功"、
  #   公网自检也 200，但线上那 5 个页面根本没变 —— 部署成功 ≠ 线上更新。
  #   现在全量传，并回读线上残留计数做自证。
  local tmp=/tmp/vibedollar_site
  ssh -o BatchMode=yes vibedollar "rm -rf $tmp && mkdir -p $tmp/js" || return 1
  scp -o BatchMode=yes site/*.html vibedollar:$tmp/ || return 1
  scp -o BatchMode=yes site/js/*.js vibedollar:$tmp/js/ || return 1
  ssh -o BatchMode=yes vibedollar "cd /opt/vibedollar/site && sudo cp $tmp/*.html . && sudo cp $tmp/js/*.js js/ && echo '  已更新 HTML 与 JS'" || return 1
  say "公网自检"
  ssh -o BatchMode=yes vibedollar 'cd /opt/vibedollar/site && echo "  版本号: $(grep -o "app.js?v=[0-9a-z]*" app.html)" && echo "  线上残留 &mdash;: $(grep -c "&mdash;" *.html | awk -F: "{s+=\$2} END {print s+0}")" && curl -s -o /dev/null -w "  HTTP %{http_code}\n" https://vibedollar.net/'
}

deploy_skill() {
  say "部署 skill 包（全量：SKILL*.md + README + references + scripts + data）"
  # ⚠️ 2026-10-19 教训：只传 SKILL*.md 会漏掉 references/scripts/data ——
  #   agent 同样会读它们，旧工具名留在那里照样让它调不存在的东西。
  local base=publish/vibedollar-skill
  tar czf /tmp/skill_full.tgz -C "$base" \
      README.md README.zh-CN.md SKILL.md SKILL.zh-CN.md SKILL-DESIGN-GUIDE.md \
      references scripts data 2>/dev/null || { echo "  tar 失败"; return 1; }
  scp -o BatchMode=yes /tmp/skill_full.tgz vibedollar:/tmp/ || return 1
  ssh -o BatchMode=yes vibedollar \
    'cd /opt/vibedollar/publish/vibedollar-skill && sudo tar xzf /tmp/skill_full.tgz && \
     echo "  已更新: $(grep -cE "^\| .vibe_[a-z_]+. \|" SKILL.md) 个工具行"'
}

# ⚠️ 部署可执行脚本必须 `install -m 755`（不是 cp）：
#   2026-09-17 部署 pg_backup.sh 时丢了可执行位 → cron 直接执行在内核层被拒（rc=126），
#   两天零日志，而运维侧只"拉最新一份"把旧文件原样抄进新日期目录，看起来照常。
#   任何退出路径都要落 log + 写 STATUS —— 静默失败比失败更贵。
#   （原记在 AOCI 的 ops/pg_backup.sh 条目 S 字段；该文件归入 scripts/ops/ 后不再单独立条目，
#     认知迁到这里，见 2026-10-21 提交。）

sync_manifest() {
  say "同步脚本清单（systemd-scripts.json）"
  # ⚠️ 2026-10-21 教训：清单只在本地 --update 刷新、**没部署到业务机**，
  #   业务机就拿旧 md5 去比新文件，巡检报「SKILL.md 线上 ≠ 仓库」—— 是假漂移。
  #   清单 26.7K 直接 scp 会触发传输阈值（多文件/大文件被 reset），gzip 后约 5K 可过。
  python scripts/check_systemd_scripts.py --update >/dev/null 2>&1 || { echo "  刷新清单失败"; return 1; }
  gzip -c scripts/systemd-scripts.json | ssh -o BatchMode=yes vibedollar \
    'gunzip > /tmp/m.json && sudo cp /tmp/m.json /opt/vibedollar/scripts/systemd-scripts.json' || return 1
  echo "  已同步（$(gzip -c scripts/systemd-scripts.json | wc -c) bytes）"
}

case "$MODE" in
  check)    check_drift ;;
  backend)  deploy_backend && sync_manifest ;;
  frontend) deploy_frontend ;;
  skill)    deploy_skill && sync_manifest ;;
  all)
    deploy_backend
    deploy_frontend
    deploy_skill
    sync_manifest
    say "收尾：跑守卫测试"
    python tests/test_doc_contract_guards.py 2>&1 | tail -2
    ;;
  *)
    echo "用法: bash scripts/deploy_manual.sh [check|backend|frontend|skill|all]"
    exit 2 ;;
esac
