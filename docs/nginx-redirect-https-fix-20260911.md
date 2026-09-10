# nginx 跳转修复：301 的 Location 由 http:// 改为相对路径（2026-09-11）

> 问题：旧博客 URL 的 301 跳转把 `Location` 写成 `http://vibedollar.net/...`，而用户访问的是
> `https://`。本次审计在检查 llms.txt 外链时发现（`/blog/gummysearch-alternatives/` 就是其中之一）。

## 根因

境外 VPS 的 nginx **只监听 80**（`listen 80;`），TLS 由 Cloudflare 终结后回源是 **http**。
而站点配置里的三条收敛跳转用的是**相对**目标：

```nginx
location = /blog/f5bot-alternatives/          { return 301 /blog/reddit-customer-discovery-tools/; }
location = /blog/gummysearch-alternatives/    { return 301 /blog/reddit-customer-discovery-tools/; }
location = /blog/syften-vs-vibedollar/        { return 301 /blog/reddit-customer-discovery-tools/; }
```

nginx 生成绝对 Location 时会用**本次请求的 scheme**（这里是 http）→ 于是返回
`Location: http://vibedollar.net/blog/...`。同一个原因还影响目录跳转（`/blog` → `/blog/`），
共 4 处。

## 修复（生产已执行）

在 server 块内加一行，让 nginx 直接发**相对** Location（客户端按原 https 解析）：

```bash
ts=$(date +%Y%m%d_%H%M%S)
sudo cp /etc/nginx/sites-enabled/vibedollar /opt/vibedollar-ops/backups/vibedollar.nginx.bak_$ts
sudo sed -i '/^server {/a\    absolute_redirect off;' /etc/nginx/sites-enabled/vibedollar
sudo nginx -t && sudo systemctl reload nginx
```

- 备份：`/opt/vibedollar-ops/backups/vibedollar.nginx.bak_20260911_014413`
- `nginx -t` 通过 → reload → `nginx active`

## 验证

| 路径 | 修复前 Location | 修复后 Location |
|---|---|---|
| `/blog/gummysearch-alternatives/` | `http://vibedollar.net/blog/reddit-customer-discovery-tools/` | `/blog/reddit-customer-discovery-tools/` |
| `/blog/f5bot-alternatives/` | 同上 | 同上 |
| `/blog/syften-vs-vibedollar/` | 同上 | 同上 |
| `/blog` | `http://vibedollar.net/blog/` | `/blog/` |

- 公网（经 Cloudflare）跟随跳转：`/blog/gummysearch-alternatives/` → `final_url=https://vibedollar.net/blog/reddit-customer-discovery-tools/`、`num_redirects=1`、最终 200 ✓
- 返回头 `cf-cache-status: DYNAMIC`（未被 Cloudflare 缓存，无需 purge）✓
- 无回归：首页/pricing/about/account/app/terms/privacy/blog/llms.txt/sitemap.xml 全 200 ✓
- 已下线资源（`/cases/` `/tools/` `/channels/`、4 篇重复博客）仍 404 ✓

## 回滚

```bash
sudo cp /opt/vibedollar-ops/backups/vibedollar.nginx.bak_20260911_014413 /etc/nginx/sites-enabled/vibedollar
sudo nginx -t && sudo systemctl reload nginx
```

## 附带：仓库 nginx 副本不再漂移

- `site/deploy/vibedollar.nginx.conf` = **生产真值**（本次已同步，含 `absolute_redirect off`）。
- 根目录 `vibedollar.nginx.conf` 长期与生产不一致（缺 `try_files $uri.html` 扩展名解析、缺
  `/ops/` 反代、缺 JS 缓存块与 301 规则）——已改为**指针说明文件**，只指向唯一真值，
  避免 `docs/review-ops.md` P2-5 那类"按仓库重部署会断链"的问题再发生。

## 仍未做（可选，非本次范围）

- **HSTS**：TLS 在 Cloudflare 终结，源站无 `Strict-Transport-Security`（`docs/review-sec.md` P3 提过）。
  建议在 **Cloudflare 侧**开 HSTS（SSL/TLS → Edge Certificates → HSTS），无需改源站。
- **CSP**：同 `review-sec.md` 的 P3 项，源站仅有 `X-Content-Type-Options` / `Referrer-Policy`。
