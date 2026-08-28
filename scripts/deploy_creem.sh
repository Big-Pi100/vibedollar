#!/usr/bin/env bash
# vibedollar Creem 支付服务部署脚本 (境外新加坡 VPS, Ubuntu)
# 用法: sudo bash scripts/deploy_creem.sh
# 说明: 安装依赖 → 校验 .env → systemd 单元 → 重载启动 → 健康检查 → 隧道规则提醒
set -euo pipefail

APP_DIR="/opt/vibedollar"
SERVICE_DIR="${APP_DIR}/creem_payment"
VENV="${APP_DIR}/.venv"
SERVICE_NAME="vibedollar-creem"
UNIT="/etc/systemd/system/${SERVICE_NAME}.service"

if [[ ! -d "${SERVICE_DIR}" ]]; then
  echo "[ERROR] 未找到 ${SERVICE_DIR} — 请先把代码同步到该目录" >&2
  exit 1
fi

# ── 1. Python 虚拟环境 + 依赖 ─────────────────────────────
if [[ ! -x "${VENV}/bin/python" ]]; then
  echo "==> 创建虚拟环境 ${VENV}"
  python3 -m venv "${VENV}"
fi
echo "==> 安装依赖"
"${VENV}/bin/pip" install --upgrade pip
"${VENV}/bin/pip" install -r "${SERVICE_DIR}/requirements.txt"

# ── 2. .env 校验 (真实凭据只进 .env, 权限 600) ─────────────
ENV_FILE="${SERVICE_DIR}/.env"
if [[ ! -f "${ENV_FILE}" ]]; then
  echo "[ERROR] 缺少 ${ENV_FILE} — 请从 .env.example 复制并填入真实值" >&2
  exit 1
fi
chmod 600 "${ENV_FILE}"
REQUIRED_VARS=(CREEM_API_KEY CREEM_WEBHOOK_SECRET CREEM_VARIANT_STARTER_ID CREEM_VARIANT_PRO_ID VIBEDOLLAR_INTERNAL_TOKEN)
for var in "${REQUIRED_VARS[@]}"; do
  val=$(grep -E "^${var}=.+" "${ENV_FILE}" | head -1 | cut -d= -f2- || true)
  if [[ -z "${val}" || "${val}" == "<"* ]]; then
    echo "[ERROR] ${ENV_FILE} 中 ${var} 未配置 (仍为占位符)" >&2
    exit 1
  fi
done
echo "==> .env 校验通过 (占位符检查)"

# ── 3. systemd 单元 ───────────────────────────────────────
echo "==> 安装 systemd 单元 ${UNIT}"
cp "${SERVICE_DIR}/deploy/vibedollar-creem.service" "${UNIT}"
systemctl daemon-reload
systemctl enable "${SERVICE_NAME}"
systemctl restart "${SERVICE_NAME}"
sleep 2

# ── 4. 健康检查 (本机 8780) ───────────────────────────────
HEALTH=$(curl -fsS http://127.0.0.1:8780/healthz || true)
if [[ "${HEALTH}" == *'"ok":true'* ]]; then
  echo "==> healthz OK: ${HEALTH}"
else
  echo "[ERROR] healthz 异常: ${HEALTH:-无响应}" >&2
  journalctl -u "${SERVICE_NAME}" -n 30 --no-pager >&2 || true
  exit 1
fi

# ── 5. 隧道规则提醒 (手动步骤) ─────────────────────────────
echo ""
echo "================================================================"
echo "部署完成。剩余手动步骤 (见 creem_payment/deploy/cloudflared-add-rule.md):"
echo "  1) ~/.cloudflared/config.yml 增加:"
echo "       hostname: mcp.vibedollar.net  path: /creem/*  service: http://127.0.0.1:8780"
echo "  2) 重载隧道: sudo systemctl restart cloudflared"
echo "  3) Cloudflare Dashboard: /creem/webhook 配置 WAF skip rule (Bot Fight Mode)"
echo "  4) Creem Dashboard: Webhook URL = https://mcp.vibedollar.net/creem/webhook"
echo "  5) 验证: curl -s https://mcp.vibedollar.net/creem/healthz"
echo "================================================================"
