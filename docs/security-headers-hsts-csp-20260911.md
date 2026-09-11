# 安全响应头落地记录 — HSTS / CSP / 反 clickjacking (2026-09-11)

> 起因: `docs/review-sec.md` P3 —— 站点只回了 `X-Content-Type-Options` 与 `Referrer-Policy`,
> 没有 HSTS、没有 CSP、没有反 clickjacking 头。
> 本文记录两轮改动(先上策略 → 再去掉 `script-src 'unsafe-inline'`)、依据、验证结果、
> 已知局限与回滚方式。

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

第二轮(2026-09-11 02:59 起生效)的最终 CSP:

```
default-src 'self'; base-uri 'self'; object-src 'none'; frame-ancestors 'none';
form-action 'self';
script-src 'self' https://static.cloudflareinsights.com;      ← 无 'unsafe-inline'
style-src 'self' 'unsafe-inline';
img-src 'self' data:; font-src 'self' data:;
connect-src 'self' https://mcp.vibedollar.net https:; frame-src 'none'; worker-src 'none';
manifest-src 'self'; upgrade-insecure-requests
```

## 2. 第一轮:先按审计结果上策略

审计脚本 `scripts/csp_audit.py`(本次新增,可复跑)扫全部 15 个 html:

| 审计项 | 结果 | 对策略的含义 |
|---|---|---|
| 外部静态资源(src/href 指向外域) | 无(只有 `rel=canonical` 与 `<a>` 外链,不受 CSP 管辖) | `default-src 'self'` 安全 |
| `<form>` | 0 个 | `form-action 'self'` 零风险 |
| `eval()` / `new Function()` / `new Worker()` | 无 | 不需要 `'unsafe-eval'` |
| 内联 `<script>` | 28 个可执行 + 22 个 `ld+json` 数据块 | 第一轮必须 `'unsafe-inline'`;数据块不执行、不受管辖 |
| 内联事件属性(onclick 等) | 2 个(pricing.html) | 同上 |
| `<style>` / `style=` | 8 个 / 62 处 | `style-src` 需要 `'unsafe-inline'`(至今保留) |
| iframe / 外部图片 | 无 | `frame-src 'none'`、`img-src 'self' data:` 安全 |
| App 工作台自定义 Base URL(`app.html#engCustomUrl`) | 支持,用户可直连任意 LLM 端点 | `connect-src` 放行 `https:`(刻意取舍:收紧成白名单会让该功能静默失效) |

## 3. 第二轮:去掉 `script-src 'unsafe-inline'`(CSP 才成为 XSS 边界)

第一轮的 CSP 挡得住外部脚本注入、`base-uri` 劫持、被 iframe 嵌套,但 `script-src` 带
`'unsafe-inline'` → **内联脚本注照样执行**,所以它不是 XSS 边界。第二轮把可执行内联块全部外置。

- 工具: `scripts/csp_externalize_inline.py`(干跑默认,`--apply` 落地;幂等,复跑报 0)
- 结果: **28 个可执行内联块 → 18 个外部 JS 文件**(`site/js/`):
  `theme-boot.js`(11 个页面共用的 142B 主题引导,内容逐字一致)、`i18n-<页面>.js`(页面文案字典
  + 语言开关渲染)、`pricing-inline1.js`(switchTab)、`app-inline1.js`、`upgrade-success-inline1.js`
- pricing.html 的 2 个内联 `onclick="switchTab('x')"` 改为监听器(按钮本来就有 `data-tab="x"`),
  绑定代码追加在 `pricing-inline1.js` 末尾
- **`<script type="application/ld+json">` 数据块保留内联**(22 个):不执行的 JSON-LD 不受
  `script-src` 管辖,外置反而破坏 SEO 结构化数据
- `index.template.html` 也一起改:它是 `scripts/gen_competitor_page.py` 的**输入模板**
  (只做 marker 替换),改模板才能保证重新生成时不会把内联脚本带回来

同步收紧的 CSP: `script-src 'self'` + Cloudflare beacon 域名(见 §4),`style-src` 仍保留
`'unsafe-inline'`。

## 4. 无头浏览器实测:我第一轮的 CSP 把 Cloudflare Web Analytics 拦掉了

用 `scripts/csp_browser_check.js`(无头 Chrome + CDP,依赖 `npm i ws`)对 8 个页面做了
"改动前 / 改动后" 双跑,第一轮策略下**每个页面都有一条 CSP 违规**:

```
Loading the script 'https://static.cloudflareinsights.com/beacon.min.js/v31edd…'
violates the following Content Security Policy directive: "script-src 'self' 'unsafe-inline'"
```

即 Cloudflare 会往 HTML 响应里注入 RUM beacon,而我的 `script-src 'self'` 把它拦了 →
CF Web Analytics 数据全丢(静态审计发现不了,只有真浏览器能暴露)。修法: `script-src` 放行
`https://static.cloudflareinsights.com`(`connect-src` 已有 `https:`,beacon 上报不受影响)。

**改动前 / 改动后对比(8 个页面)**: 探针全等 —— `data-lang`/`data-theme`/`typeof VibeLang`/
`typeof VibeTheme`/各页 `VibeLangTexts` 键数(首页 77、pricing 22、about 54、account 47、
app 212、upgrade-success 16、blog 17、对比页 6)/`[data-i18n]` 填充数/pricing 面板
`["none","block"]`;违规 **1 → 0**,JS 异常 **0 → 0**。

## 5. 部署与验证

| 轮次 | 备份 |
|---|---|
| 第一轮 vhost | `/opt/vibedollar-ops/backups/vibedollar.nginx.bak_20260911_020040` |
| 第二轮 CSP 片段 | `/opt/vibedollar-ops/backups/vibedollar-security-headers.conf.bak_20260911_025922` |
| 站点文件(外置改造) | `/opt/vibedollar-ops/backups/site.bak_20260911_025516.tar.gz` |

- 站点部署走 `scripts/deploy_site.sh`(tar 备份 → 逐文件 scp → md5 双端校验 → 公网冒烟): 33 个文件
  (15 个 html + 18 个 js)**全部 md5 一致**,首页 title 冒烟通过
- `nginx -t` 通过 → `systemctl reload nginx` → `active`
- 公网验证: CSP 头里 `script-src 'self' https://static.cloudflareinsights.com`(无 `'unsafe-inline'`)、
  `style-src 'self' 'unsafe-inline'`;14 个页面 + 6 个新 JS 全部 200;浏览器实测 0 违规 0 异常

## 6. 已知局限

1. **`style-src` 仍带 `'unsafe-inline'`** —— 8 个 `<style>` + 62 个 `style=` 属性。样式注入的危害
   远低于脚本(不能直接执行代码,但可做 UI 伪装/数据外泄)。要收紧得把这些也外置,属独立任务。
2. **`connect-src` 放行 `https:`** —— 因为 App 工作台允许用户填自定义 LLM Base URL。这是产品
   功能决定的取舍,不是疏漏。
3. **HSTS 由 origin 下发 + Cloudflare Always Use HTTPS 已开(2026-09-11 主理人操作)** ——
   本站 TLS 由 Cloudflare 终结,源站只监听 80;浏览器看到的是 origin 的响应头(CF 透传),
   所以 HSTS 生效。实测(开 Always Use HTTPS 后): `http://vibedollar.net/` → 301
   `https://vibedollar.net/`(1 跳; `/pricing.html`、`www.` 变体也都保留路径),而直接请求源站
   (80 端口 + Host 头)返回 **200 而非重定向** → **不会出现 CF 提示的 ERR_TOO_MANY_REDIRECTS**;
   https 侧 200 且 HSTS/CSP/XFO 全在。站点内容里无残留 `http://vibedollar.net` 引用
   (sitemap 中唯一的 `http://` 是 XML 命名空间)。
   可选加固: 也可在 CF 侧再开 HSTS(`SSL/TLS → Edge Certificates → HSTS`)获得 CDN 层覆盖;
   若开, 建议 max-age 与源站一致(15552000), 避免两条 HSTS 头取到不同值。
4. **未加 `includeSubDomains` / `preload`** —— `mcp.vibedollar.net`、支付相关子域独立演进,
   避免一次误配置把它们永久锁死。将来要加再单独评估。
5. **公网仍可访问 `blog/reddit-customer-discovery-tools/index.template.html`** —— 它是生成器输入,
   按 `docs/starter-reprice-runbook-20260910.md` 的口径"不该上站"(同时是重复内容页)。
   本次只做了外置改造未动可达性,是否 404/加 nginx deny 待主理人定。

## 7. 回滚

```bash
# 站点内容(含外置改造)整体回滚
sudo tar -xzf /opt/vibedollar-ops/backups/site.bak_20260911_025516.tar.gz -C /opt/vibedollar

# CSP 片段回滚到第一轮(script-src 带 'unsafe-inline')
sudo cp /opt/vibedollar-ops/backups/vibedollar-security-headers.conf.bak_20260911_025922 \
        /etc/nginx/snippets/vibedollar-security-headers.conf

# vhost 整体回滚(第一轮之前)
sudo cp /opt/vibedollar-ops/backups/vibedollar.nginx.bak_20260911_020040 \
        /etc/nginx/sites-enabled/vibedollar

sudo nginx -t && sudo systemctl reload nginx
```

局部回滚(只撤某个头): 编辑 `/etc/nginx/snippets/vibedollar-security-headers.conf`,
删除对应 `add_header` 行,`nginx -t && systemctl reload nginx`。

## 8. 相关文件

- `site/deploy/vibedollar-security-headers.conf`(单一真源: HSTS/CSP/XFO/nosniff/Referrer)
- `site/deploy/vibedollar.nginx.conf`(5 处 include 替换原先重复的 nosniff/Referrer 两行)
- `scripts/csp_audit.py`(静态审计: 外部资源/表单/内联块/内联事件/样式)
- `scripts/csp_externalize_inline.py`(外置改造工具,幂等;`--apply` 落地)
- `scripts/csp_browser_check.js`(无头 Chrome + CDP 实测: CSP 违规/JS 异常/功能探针;需 `npm i ws`)
- `site/js/theme-boot.js` 等 18 个外置文件
