#!/bin/bash
# 支付价格冒烟 (2026-09-10 建立, Starter 降价核对用)
#
# 目的: 不真付款, 验证"官方入口实际会收多少钱" —— 直接读公共下单入口返回的
# amount_cents, 再和档位定价对账。
#
# 用法:
#   bash scripts/ops/check_pay_prices.sh                 # 用内置 smoke key
#   bash scripts/ops/check_pay_prices.sh <api_key>       # 指定 key
#
# 期望 (2026-09-10 口径, 人民币定档):
#   starter = 9900 (¥99.00)   pro = 39900 (¥399.00)
#   也验证 welcome_credit 入口仍被禁 (400 invalid tier)
#
# 注意: 会在支付库里留下 NOTPAY 订单(不付款, 到期自动失效), api_key 用 smoke key
# 便于分辨; 不要用真实客户 key。
set -u
API_KEY="${1:-vibedollar_smoketest000000000000}"
BASE="${VIBE_PAY_BASE:-https://mcp.vibedollar.net}"
EXPECT_STARTER="${EXPECT_STARTER:-9900}"
EXPECT_PRO="${EXPECT_PRO:-39900}"

fail=0

order_amount() {  # $1=tier → 打印 amount_cents
    curl -s -m 30 -X POST "$BASE/pay/native" \
        -H 'Content-Type: application/json' \
        -d "{\"api_key\":\"$API_KEY\",\"email\":\"smoke@example.com\",\"tier\":\"$1\"}" \
        | python3 -c "import json,sys; d=json.load(sys.stdin); print(d.get('amount_cents','ERR:'+str(d.get('error'))))"
}

check() {  # $1=tier $2=expect
    got=$(order_amount "$1")
    if [ "$got" = "$2" ]; then
        echo "✅ $1: amount_cents=$got (= ¥$(python3 -c "print(f'{$got/100:.2f}')" 2>/dev/null || echo '?'))"
    else
        echo "❌ $1: amount_cents=$got, 期望 $2"
        fail=1
    fi
}

echo "== 下单入口价格 ($BASE) =="
check starter "$EXPECT_STARTER"
check pro "$EXPECT_PRO"

echo "== 停售档位应被拒 =="
code=$(curl -s -m 20 -o /dev/null -w '%{http_code}' -X POST "$BASE/pay/native" \
    -H 'Content-Type: application/json' \
    -d "{\"api_key\":\"$API_KEY\",\"tier\":\"welcome_credit\"}")
if [ "$code" = "400" ]; then echo "✅ welcome_credit 入口仍禁用 (HTTP 400)"; else echo "❌ welcome_credit 返回 HTTP $code (期望 400)"; fail=1; fi

exit $fail
