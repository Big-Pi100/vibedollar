#!/usr/bin/env bash
# vibedollar MCP 服务端延迟探测
#
# 目的：判断是否满足「连接器上架」的硬要求 —— 可用性 ≥99.9%、单次响应 <30s
#
# 用法（强烈建议在 VPS 上跑，排除公网网络因素）：
#   bash mcp-latency-probe.sh                              # 测公网域名
#   bash mcp-latency-probe.sh http://127.0.0.1:<port>/mcp   # 测本地监听端口（最准）
#   bash mcp-latency-probe.sh https://mcp.vibedollar.net/mcp 60   # 自定义次数
#
# 两个结果对比的意义：
#   本地端口快 / 公网域名慢  -> 瓶颈在公网（网络 / Cloudflare / 国内出口）
#   本地端口也慢            -> 瓶颈在服务端（DB / LLM / 代码）

set -u
URL="${1:-https://mcp.vibedollar.net/mcp}"
N="${2:-30}"
PAYLOAD='{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2024-11-05","capabilities":{},"clientInfo":{"name":"probe","version":"1.0"}}}'

echo "目标 : $URL"
echo "次数 : $N"
echo "-----------------------------------------------------------"

ok=0
fail=0
tmp=$(mktemp)

for i in $(seq 1 "$N"); do
  out=$(curl -s -o /dev/null -w "%{http_code}|%{time_starttransfer}|%{time_total}" \
        -X POST "$URL" \
        -H "Content-Type: application/json" \
        -H "Accept: application/json, text/event-stream" \
        -d "$PAYLOAD" --connect-timeout 5 --max-time 30)
  code=$(printf '%s' "$out" | cut -d'|' -f1)
  ttfb=$(printf '%s' "$out" | cut -d'|' -f2)
  tot=$(printf '%s'  "$out" | cut -d'|' -f3)

  if [ "$code" = "200" ]; then
    ok=$((ok + 1))
    printf '%s\n' "$ttfb" >> "$tmp"
    printf '%3d  OK    http=%s  ttfb=%.3fs  total=%.3fs\n' "$i" "$code" "$ttfb" "$tot"
  else
    fail=$((fail + 1))
    printf '%3d  FAIL  http=%s  (%.3fs)\n' "$i" "$code" "$tot"
  fi
done

echo "-----------------------------------------------------------"
echo "成功 $ok / $N    失败 $fail"
printf "可用性: %.1f%%\n" "$(awk -v a="$ok" -v n="$N" 'BEGIN{printf "%.1f", a*100/n}')"
echo "要求  : ≥99.9%  —— $N 次里最多允许 0 次失败（$N<1000 时任何 1 次失败即不达标）"
echo

if [ -s "$tmp" ]; then
  sort -n "$tmp" | awk '
    {v[NR]=$1; s+=$1}
    END{
      n=NR;
      printf "ttfb 最快 %.3fs   中位 %.3fs   P95 %.3fs   最慢 %.3fs   平均 %.3fs\n",
             v[1], v[int((n+1)/2)], v[int(n*0.95)==0?1:int(n*0.95)], v[n], s/n;
      printf "30s 判定: %s\n", (v[n] < 30 ? "全部达标" : "有请求超过 30s");
    }'
fi
rm -f "$tmp"

echo
echo "提示：本机 / 公网结果受网络影响大，务必在 VPS 上再跑一次本地端口做对比。"
