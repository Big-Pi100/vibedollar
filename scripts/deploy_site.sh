#!/bin/bash
# deploy_site.sh — 站点安全部署 (2026-08-31 首页覆盖事故防复发)
#
# 事故教训 (index-overwrite-incident-20260831): 手写 scp 多文件到同一目标目录
# 无法区分归属 — blog/index.html 误传 site/ 覆盖首页 9.5h 无人发现。
# 本脚本固化: 逐文件指定目标 + 部署前 tar 备份 + 上传后 md5 校验 + 公网冒烟。
#
# 用法:
#   ./deploy_site.sh "本地路径1:VPS相对路径1" ["本地路径2:VPS相对路径2" ...]
#   例: ./deploy_site.sh \
#         "site/index.html:index.html" \
#         "site/blog/index.html:blog/index.html" \
#         "site/sitemap.xml:sitemap.xml"
#   VPS_HOST 环境变量覆盖主机别名 (默认 vibedollar)
set -u

HOST="${VPS_HOST:-vibedollar}"
VPS_ROOT="/opt/vibedollar/site"
BACKUP_DIR="/opt/vibedollar-ops/backups"
TS=$(date +%Y%m%d_%H%M%S)

if [ $# -lt 1 ]; then
    echo "用法: $0 \"本地路径:VPS相对路径\" [...]" >&2
    exit 1
fi

# ① 部署前 tar 备份 site/ (与 nginx 备份同先例)
# 2026-09-10 修复: /opt/vibedollar-ops/backups 是 root 所有, 普通用户不可写
# → 备份改用 sudo tar; sudo 不可用时回退到 ~/site.bak_*.tar.gz (仍留一份可回滚)
echo "① 备份 site/ → ${BACKUP_DIR}/site.bak_${TS}.tar.gz"
if ssh -o ConnectionAttempts=5 -o ConnectTimeout=15 "$HOST" \
    "sudo -n tar -czf ${BACKUP_DIR}/site.bak_${TS}.tar.gz -C ${VPS_ROOT}/.. site && echo BACKUP_OK" \
    | grep -q BACKUP_OK; then
    echo "   备份完成: ${BACKUP_DIR}/site.bak_${TS}.tar.gz"
else
    echo "   ⚠️ sudo 备份不可用 → 回退到 ~/site.bak_${TS}.tar.gz"
    ssh -o ConnectionAttempts=5 -o ConnectTimeout=15 "$HOST" \
        "tar -czf ~/site.bak_${TS}.tar.gz -C ${VPS_ROOT}/.. site && echo BACKUP_OK" \
        | grep -q BACKUP_OK || { echo "❌ 备份失败 — 中止部署"; exit 1; }
    echo "   备份完成: ~/site.bak_${TS}.tar.gz"
fi

# ② 逐文件 scp (每个文件明确目标路径)
for pair in "$@"; do
    src="${pair%%:*}"
    dst="${pair#*:}"
    [ -f "$src" ] || { echo "❌ 本地文件不存在: $src"; exit 1; }
    echo "② 上传 $src → ${VPS_ROOT}/${dst}"
    scp -o ConnectionAttempts=5 -o ConnectTimeout=15 "$src" "$HOST:${VPS_ROOT}/${dst}" \
        || { echo "❌ 上传失败: $src"; exit 1; }
done

# ③ md5 双端校验 (上传后一致性)
echo "③ md5 校验"
for pair in "$@"; do
    src="${pair%%:*}"
    dst="${pair#*:}"
    local_md5=$(md5sum "$src" | cut -d' ' -f1)
    remote_md5=$(ssh -o ConnectionAttempts=5 -o ConnectTimeout=15 "$HOST" \
        "md5sum ${VPS_ROOT}/${dst} | cut -d' ' -f1")
    if [ "$local_md5" = "$remote_md5" ]; then
        echo "   ✅ $dst ($local_md5)"
    else
        echo "   ❌ $dst 校验不一致: 本地 $local_md5 vs VPS $remote_md5"
        exit 1
    fi
done

# ④ 公网冒烟 (关键页面 title 内容抽查 — 防"覆盖成功但破坏既有页面" — 失败即中止)
# 2026-09-11 修复: 原来只 curl 一次 — Cloudflare 偶发返回空响应, 会把"其实已成功"的部署
# 判成失败(实测发生过一次, 33 个文件 md5 都过了却被判失败)。改成重试 4 次。
echo "④ 公网冒烟"
_home_title=""
for _i in 1 2 3 4; do
    _home_title=$(curl -s -m 15 "https://vibedollar.net/?v=deploy_${TS}_${_i}" \
        | grep -o "<title>[^<]*</title>" | head -1)
    echo "$_home_title" | grep -q "Find customers" && break
    echo "   ⚠️ 第 ${_i} 次冒烟未取到 title, 重试..."
    sleep 2
done
if echo "$_home_title" | grep -q "Find customers"; then
    echo "   首页 title 正常: $_home_title"
else
    echo "   ❌ 首页 title 异常: ${_home_title:-'无 title 标签'} — 中止部署"
    exit 1
fi

# ④b 口径抽查 (可选 — 设 SITE_EXPECT_GREP='$19' 即断言目标页含该串)
# 2026-09-10 加: 防"上传成功但内容没生效"(缓存/传错文件) 静默通过
# 2026-09-11 修: 原实现写死 pricing.html — 断言其它页面时必然失败并把部署判成中止
#   (文件其实已上传成功)。新增 SITE_EXPECT_PATH 指定目标页 (默认 pricing.html)。
if [ -n "${SITE_EXPECT_GREP:-}" ]; then
    _expect_path="${SITE_EXPECT_PATH:-pricing.html}"
    _page=$(curl -s -m 15 "https://vibedollar.net/${_expect_path}?v=deploy_${TS}")
    if echo "$_page" | grep -qF "$SITE_EXPECT_GREP"; then
        echo "   ✅ ${_expect_path} 含 '${SITE_EXPECT_GREP}'"
    else
        echo "   ❌ ${_expect_path} 不含 '${SITE_EXPECT_GREP}' — 中止部署"
        exit 1
    fi
fi

echo "✅ 部署完成 (备份 site.bak_${TS}.tar.gz)"
