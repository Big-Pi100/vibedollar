# 安全响应头落地记录 — HSTS / CSP / 反 clickjacking (2026-09-11)

> 起因: `docs/review-sec.md` P3 —— 站点只回了 `X-Content-Type-Options` 与 `Referrer-Policy`,
> 没有 HSTS、没有 CSP、没有反 clickjacking 头。
> 本文记录改动内容、依据、验证结果、已知局限与回滚方式。

## 1. 改动内容

新增单一真源片段 `site/deploy/vibedollar-security-headers.conf`,部署到
`/etc/nginx/snippets/vibedollar-security-headers.conf`,并在 `vibedollar.nginx.conf` 里
**include 5 次**: server 级 1 次 + 4 个自写 `add_header` 的 location 各 1 次。

为什么必须 include 这么多次: nginx 的 `add_header` **不跨层级继承** —— 只要某个 location
自己写了 `add_header`(本站 4 个 location 都写了 `Cache-Control`),上层 server 级的
`add_header` 就全部失效。server 级 include 负责那 3 条只 `return 301` 的 location。

下发的新头(全部 `always`,含 4xx/5xx):

| 头 | 值 |
|---|---|
| `Strict-Transport-Security` | `max-age=15552000`(180 天,不含 includeSubDomains / preload) |
| `X-Frame-Options` | `SAMEORIGIN` |
| `Content-Security-Policy` | 见下 |
| `X-Content-Type-Options` | `nosniff`(原有) |
| `Referrer-Policy` | `no-referrer`(原有) |

```
default-src 'self'; base-uri 'self'; object-src 'none'; frame-ancestors 'none';
form-action 'self'; script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline';
img-src 'self' data:; font-src 'self' data:;
connect-src 'self' https://mcp.vibedollar.net https:; frame-src 'none'; worker-src 'none';
manifest-src 'self'; upgrade-insecure-requests
```

## 2. CSP 取值的依据(先审计再上策略)

审计脚本 `scripts/csp_audit.py`(本次新增,可复跑)扫全部 15 个 html:

| 审计项 | 结果 | 对策略的含义 |
|---|---|---|
| 外部静态资源(src/href 指向外域) | 无(只有 `rel=canonical` 与 `<a>` 外链,不受 CSP 管辖) | `default-src 'self'` 安全 |
| `<form>` | 0 个 | `form-action 'self'` 零风险 |
| `eval()` / `new Function()` / `new Worker()` | 无 | 不需要 `'unsafe-eval'` |
| 内联 `<script>` | 27 个 | `script-src` 必须 `'unsafe-inline'` |
| 内联事件属性(onclick 等) | 2 个(pricing.html) | 同上 |
| `<style>` / `style=` | 8 个 / 62 处 | `style-src` 必须 `'unsafe-inline'` |
| iframe / 外部图片 | 无 | `frame-src 'none'`、`img-src 'self' data:` 安全 |
| App 工作台自定义 Base URL(`app.html#engCustomUrl`) | 支持,用户可直连任意 LLM 端点 | `connect-src` 放行 `https:`(刻意取舍:收紧成白名单会让该功能静默失效) |

## 3. 部署与验证

- 备份: `/opt/vibedollar-ops/backups/vibedollar.nginx.bak_20260911_020040`
- `nginx -t` 通过 → `systemctl reload nginx` → `active`
- 远端文件与本地 md5 一致(nginx.conf `b93b02b6…` / 片段 `1bbd158e…`)

验证(origin 直连绕开 Cloudflare + 公网经 Cloudflare 各一次):

| 请求 | 结果 |
|---|---|
| `http://43.160.214.151/` (Host: vibedollar.net) | 200 + HSTS/CSP/XFO/nosniff/Referrer 全在 |
| `https://vibedollar.net/` | 同上,`cf-cache-status: DYNAMIC` |
| `https://vibedollar.net/js/account.js` | 200 + CSP/HSTS(JS 也带头,无害) |
| `https://vibedollar.net/blog/gummysearch-alternatives/` | 301 `Location: /blog/reddit-customer-discovery-tools/` + 新头(server 级 include 生效) |
| 16 个页面/资产端点 | 全部 200(4 篇博客目录、llms.txt、sitemap.xml、robots.txt、404.html 等) |

## 4. 已知局限(不要误读为"已解决 XSS")

1. **`script-src` 带 `'unsafe-inline'`** —— 27 个内联脚本是当前架构的一部分(无构建步骤的静态站),
   所以 CSP 在这里**不是** XSS 边界。它挡的是:外部脚本注入、`base-uri` 劫持、插件/对象、
   表单劫持、被 iframe 嵌套。要真正拿到 XSS 防护,得把内联脚本改成外部文件或引入
   nonce/hash(那需要给部署流程加哈希生成,属于后续独立任务)。
2. **HSTS 由 origin 下发** —— 本站 TLS 由 Cloudflare 终结,源站只监听 80;浏览器看到的是
   origin 的响应头(CF 透传),所以 HSTS 生效。但 `http://vibedollar.net/` 目前**仍返回 200**
   (Cloudflare "Always Use HTTPS" 未开),首次用 http 访问的用户拿不到 HSTS 保护。
   建议主理人在 Cloudflare 打开 `SSL/TLS → Edge Certificates → Always Use HTTPS`;
   若要更彻底,再开 CF 的 HSTS(届时可能出现两条 HSTS 头,浏览器取第一条,值相同无副作用)。
3. **未加 `includeSubDomains` / `preload`** —— `mcp.vibedollar.net`、支付相关子域独立演进,
   避免一次误配置把它们永久锁死。将来要加再单独评估。

## 5. 回滚

```bash
# 恢复改动前的 vhost(片段留着不影响,include 已被移除)
sudo cp /opt/vibedollar-ops/backups/vibedollar.nginx.bak_20260911_020040 \
        /etc/nginx/sites-enabled/vibedollar
sudo nginx -t && sudo systemctl reload nginx
```

局部回滚(只撤某个头): 编辑 `/etc/nginx/snippets/vibedollar-security-headers.conf`,
删除对应 `add_header` 行,`nginx -t && systemctl reload nginx`。

## 6. 相关文件

- `site/deploy/vibedollar-security-headers.conf`(新,单一真源)
- `site/deploy/vibedollar.nginx.conf`(5 处 include 替换原先重复的 nosniff/Referrer 两行)
- `scripts/csp_audit.py`(新,审计脚本)
