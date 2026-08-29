#!/bin/bash
# 素材底座部署链 (取代手动 tar — 2026-08-29 版本化)
# 用法: bash scripts/deploy_material.sh [VPS_HOST]
# VPS_HOST 默认 vibedollar (ssh config)
set -e
HOST="${1:-vibedollar}"
echo "==> 部署 case_sources 到 $HOST"
cd "$(dirname "$0")/.."
tar czf /tmp/cs_deploy.tar.gz --exclude='__pycache__' case_sources/
scp -q /tmp/cs_deploy.tar.gz "$HOST":/tmp/cs_deploy.tar.gz
ssh "$HOST" "cd /opt/vibedollar && tar xzf /tmp/cs_deploy.tar.gz && \
  sudo rm -rf case_sources/__pycache__ case_sources/material/__pycache__ && \
  echo '==> 部署完成: case_sources/' && \
  ls case_sources/ && \
  echo '==> 语法验证' && \
  /opt/vibedollar/venv/bin/python -m py_compile case_sources/material/scheduler.py \
    case_sources/material/run.py case_sources/material/collector.py && \
  echo 'OK'"
echo "==> 完成"
