#!/bin/bash
# 2026-09-13 紧急: 回滚我刚覆盖的线上看守 (误用仓库旧版删掉 C6/C2' 阶段) + dump 真身
set -u
DST=/opt/vibedollar/_pool_phase_supervisor.sh
BAK=$(ls -t /opt/vibedollar/backup/pool_phase_supervisor.sh.pre_gatefix_* 2>/dev/null | head -1)
echo "=== 备份文件: $BAK"
[ -n "$BAK" ] || { echo "NO_BACKUP — 停止"; exit 1; }
echo "备份 md5: $(md5sum "$BAK" | cut -d' ' -f1)  当前线上 md5: $(md5sum "$DST" | cut -d' ' -f1)"
echo "--- 备份里的阶段列表 (应有 C6/C2')"
grep -n "阶段" "$BAK" | head -12
echo
echo "=== 回滚 (备份 → 线上)"
sudo -n cp "$BAK" "$DST" 2>/dev/null || cp "$BAK" "$DST"
echo "回滚后线上 md5: $(md5sum "$DST" | cut -d' ' -f1)"
bash -n "$DST" && echo BASH_SYNTAX_OK
sudo -n systemctl restart pool-phase 2>/dev/null || systemctl restart pool-phase
sleep 15
echo "pool-phase=$(systemctl is-active pool-phase)"
echo
echo "=== 真身全文 (供打补丁用)"
sudo -n cat "$DST" 2>/dev/null || cat "$DST"
