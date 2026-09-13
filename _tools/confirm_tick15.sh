#!/bin/bash
# 确认: 第 15 轮 tick (00:49:54) 是否真的自动抽了一个 sub
PG="sudo -u postgres psql -d vibedollar -tA"
echo "=== sub_safety 全部行 (按 fetched_at 升序) ==="
$PG -c "SELECT to_char(fetched_at, 'HH24:MI:SS') || '  ' || sub || '  c_rate=' || coalesce(c_removal_rate::text,'-') || '  n=' || coalesce(c_sample_n::text,'-') || '  src=' || coalesce(source,'-') FROM sub_safety ORDER BY fetched_at"
echo
echo "=== 关键判定: 00:49:5x~00:50:0x 是否有行 (≈ tick15, 非我手动预填的 20 个) ==="
$PG -c "SELECT 'tick15_row=' || coalesce(string_agg(sub, ','), '(none)') FROM sub_safety WHERE fetched_at >= '2026-09-14 00:49:50' AND fetched_at < '2026-09-14 00:50:05'"
echo
echo "=== 覆盖进度 ==="
$PG -c "SELECT 'anchors_active=' || (SELECT count(DISTINCT lower(sub)) FROM sub_monitor WHERE status='active') || '  sampled=' || (SELECT count(*) FROM sub_safety) || '  tier2_pending=' || (SELECT count(*) FROM (SELECT DISTINCT lower(m.sub) s FROM sub_monitor m WHERE m.status='active' AND EXISTS (SELECT 1 FROM product_sub_list p WHERE lower(p.sub)=lower(m.sub))) a LEFT JOIN sub_safety s2 ON s2.sub=a.s WHERE s2.sub IS NULL)"
