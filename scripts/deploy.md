# vibedollar 部署指南（正式路线）

> 更新：2026-08-07 — 正式部署路线确认：**腾讯云新加坡 VPS + Cloudflare 全托管**
> 决策来源：产品决策（公开品牌 vibedollar.net）+ 用户基础设施模式（Cloudflare 转发解决国内直连）

---

## 部署架构总览

```
国内/海外用户 ──> Cloudflare 边缘（CDN 缓存 + 隧道入口）
                    │
                    ├── vibedollar.net      → CDN 代理（橙云朵）→ 回源 → 新加坡 VPS:80
                    │                            └── Nginx 服务静态站 site/（GEO 306 页）
                    │
                    └── mcp.vibedollar.net  → cloudflared 隧道 → 新加坡 VPS localhost
                                                └── MCP server（FastMCP，stdio/HTTP）
```

| 组件 | 方案 | 说明 |
|:----|:-----|:-----|
| 服务器 | 腾讯云新加坡（另租，2C2G 够用） | 静态站 + MCP server 同台 |
| 域名 | vibedollar.net（注册商 DNSPod 不变） | **NS 迁到 Cloudflare（免费）** |
| 静态站 | Nginx + site/（CDN 代理缓存） | 306 页 HTML 全球加速 |
| MCP | cloudflared 隧道（不暴露端口） | 动态 API，安全转发 |
| SSL | Cloudflare 免费证书（自动） | 无需手动配置 |

**为什么：** 国内直连新加坡 IP 不稳定（你已验证），Cloudflare 中转解决；静态站吃 CDN 缓存红利（AI 爬虫抓得快），MCP 走隧道零暴露。

---

## 零. 域名 NS 迁移（一次性，免费）

> 域名注册商（DNSPod）**不用变**，只改 DNS 服务器（NS）指向 Cloudflare。

1. 注册/登录 [Cloudflare](https://dash.cloudflare.com) → Add site → 输入 `vibedollar.net` → 选 **Free 计划**
2. Cloudflare 扫描现有 DNS（现在没有记录，跳过）→ 拿到两个 NS（如 `xxx.ns.cloudflare.com` / `yyy.ns.cloudflare.com`）
3. 去 [DNSPod 控制台](https://console.dnspod.cn) → 域名管理 → vibedollar.net → 修改 DNS 服务器 → 填 Cloudflare 的两个 NS
4. 等待生效（通常 5 分钟-24 小时，Cloudflare 面板会提示 Active）
5. **费用：$0**（Cloudflare Free 计划，DNS 托管免费；DNSPod 只当注册商，续费照常）

---

## 一. DNS 记录规划（Cloudflare 面板）

| 类型 | 名称 | 内容 | 代理 | 用途 |
|:----|:----|:-----|:----|:----|
| A | `@` | 43.160.214.151 | ⚪ 橙云朵 ON | GEO 静态站（CDN 缓存） |
| CNAME | `www` | `vibedollar.net` | ⚪ 橙云朵 ON | www 跳转 |
| CNAME | `mcp` | `<tunnel-id>.cfargotunnel.com` | 🔵 灰云朵 OFF（隧道自带） | MCP server 隧道 |

> 说明：根域 A 记录橙云朵 = Cloudflare 代理 + CDN 缓存静态站；mcp 子域走隧道（隧道 DNS 记录由 cloudflared 自动创建，或在面板手动加 CNAME 到隧道域名）。

---

## 二. 服务器初始化（腾讯云新加坡 VPS）

```bash
# 1. 基础环境
sudo apt update && sudo apt install -y nginx python3-pip git

# 2. 安装 cloudflared（隧道客户端）
wget -q https://github.com/cloudflare/cloudflared/releases/latest/download/cloudflared-linux-amd64 -O /usr/local/bin/cloudflared
chmod +x /usr/local/bin/cloudflared

# 3. 克隆项目（或 rsync site/ + mcp_server.py）
git clone git@github.com:Big-Pi100/vibedollar.git /opt/vibedollar
```

---

## 三. 静态站部署（Nginx + CDN）

```bash
# site/ 放到 /var/www/vibedollar/site
sudo mkdir -p /var/www/vibedollar
sudo cp -r /opt/vibedollar/site /var/www/vibedollar/site
```

```nginx
# /etc/nginx/sites-available/vibedollar
server {
    listen 80;
    server_name vibedollar.net www.vibedollar.net;
    root /var/www/vibedollar/site;
    index index.html;

    # 静态缓存（配合 Cloudflare CDN 双缓存）
    location ~* \.(html|css|js|png|jpg|svg|xml|txt)$ {
        expires 1h;
        add_header Cache-Control "public";
    }

    # 安全头
    add_header X-Content-Type-Options nosniff;
    add_header Referrer-Policy no-referrer;
}
```

```bash
sudo ln -s /etc/nginx/sites-available/vibedollar /etc/nginx/sites-enabled/
sudo nginx -t && sudo systemctl reload nginx
```

> HTTPS：Cloudflare 自动签发证书（Full strict 模式），VPS 上 80 端口即可，无需自己配证书。

---

## 四. MCP server 部署（cloudflared 隧道）

```bash
# 1. 登录 Cloudflare 账号（浏览器 OAuth）
cloudflared tunnel login

# 2. 创建隧道
cloudflared tunnel create vibedollar-mcp

# 3. 配置 ~/.cloudflared/config.yml
#    tunnel: <tunnel-id>
#    credentials-file: /root/.cloudflared/<tunnel-id>.json
#    ingress:
#      - hostname: mcp.vibedollar.net
#        service: http://localhost:8769
#      - service: http_status:404

# 4. 绑定 DNS（隧道自动在 Cloudflare 创建 mcp.vibedollar.net 记录）
cloudflared tunnel route dns vibedollar-mcp mcp.vibedollar.net

# 5. 安装依赖（mcp_server + pipeline 链路）
pip install fastmcp requests PyYAML
#   ⚠️ requests 必装：vibe_knowledge 链路 import pipeline.llm → requests，
#      缺了会崩（2026-08-08 部署踩坑，0 用户时代未暴露）

# 5b. 同步 anysearch skill（vibe_reddit 依赖，必做！）
#     search.py 从 ~/.workbuddy/skills/anysearch 找 CLI（Path.home()）
#     ⚠️ 缺了 vibe_reddit 永远返回空结果（容错吞错，2026-08-08 部署踩坑）
#     VPS 以 ubuntu 用户跑 service → 同步到 /home/ubuntu/.workbuddy/skills/
#     （sudo 调试另放一份 /root/.workbuddy/skills/）
#     从本地机器打包同步：tar czf anysearch-skill.tgz -C ~/.workbuddy/skills anysearch
#     scp anysearch-skill.tgz <vps>:/tmp/ && ssh <vps> "
#       sudo mkdir -p /home/ubuntu/.workbuddy/skills && sudo tar xzf /tmp/anysearch-skill.tgz -C /home/ubuntu/.workbuddy/skills/
#       sudo chown -R ubuntu:ubuntu /home/ubuntu/.workbuddy/skills/anysearch"
#     ⚠️ .env 内含 ANYSEARCH_API_KEY，随包同步（生产 reddit 需要）

# 6. 启动 MCP server（systemd 守护，HTTP 模式）
python3 /opt/vibedollar/mcp_server.py --transport http --host 127.0.0.1 --port 8769

# 7. 启动隧道（systemd）
cloudflared tunnel run vibedollar-mcp
```

> 传输模式：MCP server 已支持 HTTP 传输（`--transport http`，默认端口 8769），由 cloudflared 隧道转发到公网。**请勿用 stdio 模式部署**（stdio 无 HTTP header，鉴权会全部拒绝——`CurrentHeaders()` 在 stdio 下为空）。

---

## 五. canonical 域名一致性

- 生成器默认 `SITE_URL=https://vibedollar.net`（在 `geo_site_generator.py` 的 `DOMAIN` 常量）
- 预览阶段（CloudStudio）用环境变量覆盖为沙箱域名
- **上线切换**：正式部署后重新跑一次 `geo-publish`，确保 sitemap/canonical 指向 vibedollar.net

---

## 六. 验证清单（每次部署后）

```bash
python scripts/check_ai_crawlable.py --local                          # 本地产物
python scripts/check_ai_crawlable.py https://vibedollar.net          # 正式站
python scripts/check_ai_crawlable.py https://mcp.vibedollar.net      # MCP 隧道
```

通过标准：robots 放行全部 6 个 AI bot / llms.txt 首行标题 / sitemap 合法 XML / 首页含 JSON-LD / 抽样案例页 200。

**MCP 服务验证（重要：必须真实调用全部工具，不能只看进程/端口）**：

```bash
# ① 进程 + 端口 + DB 迁移
systemctl is-active mcp-server cloudflared
sudo ss -tlnp | grep 8769
# DB: api_keys 有 tier 列、subscriptions 表存在（幂等迁移自动执行）

# ② 注册测试账号 → 验证注册($1, tier=free)
python3 -c "import sys; sys.path.insert(0,'/opt/vibedollar'); import mcp_server; \
print(mcp_server.vibe_register(email='verify@example.com'))"

# ③ Header 鉴权（Bearer 过 / 无 header 拒）+ balance(tier+quota)
# ④ vibe_knowledge 真实调用（缺 requests 会崩；free 档应返回聚合视图 view=aggregate）
# ⑤ vibe_reddit 真实搜索（缺 anysearch skill 会返回 0 帖——容错吞错，必须看 posts 数量）
```

> 2026-08-08 部署教训：`vibe_reddit` 缺 anysearch skill 时返回 `posts=0`（ok=True 不报错），
> 只有真实调用并检查返回条数才能发现。同理 `vibe_knowledge` 缺 requests 直接崩。

---

## 七. CloudStudio 沙箱（仅开发期预览）

1. 推送 `site/` 到 CloudStudio（静态文件服务，端口 3000）
2. 拿到预览 URL → `check_ai_crawlable.py https://xxx.cloudstudio.space`
3. 预览域名用于开发期验证；**正式流量走 vibedollar.net**（VPS + Cloudflare）

---

## Phase 2 待办（部署相关）

- [x] MCP server 增加 HTTP 传输模式（`mcp.run(transport="http", port=8769)`），供隧道转发（已实现：`python mcp_server.py --transport http`）
- [x] MCP 鉴权改为 HTTP Header（`Authorization: Bearer <key>`，备选 `Api-Key`），工具参数不再传 api_key（v1.1 已完成）
- [ ] 服务器 systemd 服务单元（mcp_server + cloudflared 自启）
- [ ] 案例页切换扁平 URL（`/cases/{slug}.html`，待定）
- [ ] `llms-full.txt` 全量正文版（AI 深度抓取）
- [ ] `404.html` + robots 放行策略复查（CCBot 可选）
- [ ] 腾讯云安全组：仅放行 22/80（443 由 Cloudflare 终结）；若全走隧道可只留 22

---

## 八. Python / 脚本变更部署（canonical，2026-09-14 owner "部署"）

> **背景（三次实测事故，都在 2026-09）**：
> 1. **忘部署**：CI 只同步 `site/`（+ `knowledge/`、`case_sources/`、部分 `scripts/`），
>    `vibedollar_v2/**` 与 `scripts/systemd-scripts.json` **不在 CI 里** → 仓库改了线上没改，
>    **静默漂移**。
> 2. **带 CRLF 上线**：Windows 工作区是 CRLF，直接 scp 会把 CRLF 带上线 → 巡检 §13 报
>    "线上 ≠ 仓库"；2026-09-14 我按"代码漂移"查了半天，最后发现线上与 `HEAD` blob
>    **逐字节相同**（差的只是行尾）。
> 3. **忘刷清单**：改了被 systemd 执行的脚本却不同步 `scripts/systemd-scripts.json`
>    → 巡检 §13 立刻报 🔴（假警报，2026-09-14 两处）。

**一条命令**（本地跑；自动完成 LF 归一 → 备份 → 安装 → 刷清单 → 重启 → 双端 md5 自证）：

```bash
python scripts/deploy_python.py vibedollar_v2/mcp_server.py \
                               vibedollar_v2/pipeline/outreach_advice.py
python scripts/deploy_python.py --check-only                 # 只比对: 线上 vs 仓库
python scripts/deploy_python.py --check-only --scope scripts/ops
```

| 风险 | 脚本动作 |
|:--|:--|
| **CRLF 上线** | 读工作区字节 → `\r\n`→`\n` → **只传 LF**；发现 CRLF 会打印行数 |
| **线上领先仓库** | 检测到未提交改动 → ⚠️ 提醒"部署后立刻提交"（部署前先 commit 更稳） |
| **忘刷清单** | 部署文件在清单内 → 自动 `check_systemd_scripts.py --update` + **清单一起部署** |
| **忘了重启** | 按映射重启：`mcp_server.py`→`mcp-server`；`v3_scheduler.py`→`v3-backend`；`pipeline/**`→两者 |
| **部署后说不清** | 旧版备份 `backup/deploy_<ts>/` + 打印双端 md5 + 跑 `--check`（漂移必须 0） |

**与门禁互锁**：`scripts/prepush_check.py` 第 10 项断言"清单与仓库一致" ——
改了被 systemd 执行的脚本而没刷清单，**push 就会被拦住**，所以线上不会再出现假 🔴。

