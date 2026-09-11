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

用 `scripts/site-verify/csp_browser_check.js`(无头 Chrome + CDP,依赖 `npm i ws`)对 8 个页面做了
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
5. ~~公网仍可访问 `blog/reddit-customer-discovery-tools/index.template.html`~~ —— **已解决(2026-09-11 晚)**：
   nginx 对该路径返回 `410 Gone`，且模板已**移出部署树**至 `templates/competitor-page.template.html`
   （`gen_competitor_page.py` 默认路径与 `sync_nav.py` 映射同步改），服务器上的旧副本已删除。
   现在即使没有 nginx 规则也不可能被部署上站。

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
- `scripts/site-verify/`(无头 Chrome + CDP 验证工具组: csp_browser_check / style_snapshot / style_diff / functional_check / qr_check;用法见该目录 README)
- `site/js/theme-boot.js` 等 18 个外置文件


## 9. 第三轮: `style-src` 也收紧成 `'self'`（2026-09-11 下午）

`script-src` 干净后，`style-src` 还带着 `'unsafe-inline'`（9 个 `<style>` 块 + 84 处 HTML
`style=` + 29 处 JS 模板串里的 style）。这一轮全部外置：

| 形态 | 处置 |
|---|---|
| 7 个 `<style>` 块（about/account/app/blog/index/pricing/upgrade-success） | → `/css/page-<页>.css`，原位换成 `<link>`（空块 2 个直接删） |
| 84 处 HTML `style="…"`（44 种声明） | → 工具类，规则汇总到 `/css/utilities.css`（59 条） |
| 29 处 JS 模板串里的 style（account.js 6 / app.js 23） | 同上；已有 class 的标签做合并（`class="empty" style="padding:14px"` → `class="empty u-padding-14px"`） |
| 二维码库 `qrcode.min.js`（vendored） | 见 §10 |

工具：`scripts/csp_externalize_styles.py`（干跑默认、`--apply` 落地、`--rewrite-utils` 重写重要度策略）。

### 9.1 关键取舍：哪些工具类带 `!important`

- 内联样式天然优先于**普通**声明，只有作者的 `!important` 能压过它 → 大多数工具类需要
  `!important` 才能等价（实测反例：`about.html` 的 `<ol class="…">` 丢了 `padding:0`
  （被更具体的页面 CSS 压过，OL 多出 22px 缩进）、首页某段丢了 `margin-top:14px`）。
- 但站内 JS 用 CSSOM 切状态（`.style.display / color / width / borderColor / boxShadow /
  position / opacity`），一旦工具类带 `!important` 就会**压过 CSSOM 赋值** —— 实测把
  **定价页 CNY 选项卡**、**app 工作台认证侧栏**、**upgrade-success 套餐徽章**全点不开了。
- 最终策略：`display` 不带 `!important`（其余属性都带）。`display` 是唯一需要在页面加载后
  被 JS 覆盖的初始隐藏态；其余 CSSOM 改点用 `setProperty(prop, value, 'important')` 精确压制：
  - `app.js` 的 `#sdStatus` 状态色：`st.style.setProperty('color', 'var(--ok-fg)', 'important')`
  - `app.js` 的 `showView()`：显示时同时摘掉 `u-display-none` 类（原来靠"清空内联 display"，
    现在隐藏态在 class 上，光清内联已经不管用）

### 9.2 踩到的坑：资产版本号必须跟着内容走

工作过程中出现两次"代码已部署但页面还是旧行为"，根因都是 **`?v=` 没跟着改**：
Cloudflare 对 `/js/app.js?v=20260910b`、`/css/utilities.css?v=20260911d` 已有缓存条目
（`cf-cache-status: HIT`，浏览器侧另有 4h 缓存），同一个 URL 内容变了也会继续发旧的 →
表现为"补丁明明部署了却没生效"。规矩：**任何 JS/CSS 内容变更，必须同步 bump 引用它的页面里的
`?v=`**（本轮统一提到 `20260911h` 系列）。为此 `scripts/deploy_site.sh` 的冒烟步骤也加了重试
（Cloudflare 偶发空响应会把已成功的部署判成失败）。

## 10. 二维码库的本地改动（vendored 偏离上游）

`site/js/qrcode.min.js` = qrcodejs@1.0.0，其**表格渲染分支**用内联 style 画单元格
（尺寸/明暗色是动态值，没法写死进静态 CSS）。处理方式：

- `<table style="border:0;border-collapse:collapse;">` → `<table class="vibe-qr">`
- `<td style="…width:Npx;height:Npx;background-color:…">` → `<td class="d|l">`
- 动态值改由**容器上的 CSS 变量**提供（`--qr-w/--qr-h/--qr-dark/--qr-light`，用
  `style.setProperty` 注入 —— CSSOM 不受 CSP 限制）；`vibe.css` 里新增 `.vibe-qr` 规则。
- ⚠️ 这意味着 `docs/vibedollar-web-selfservice-design.md` 里"与 jsdelivr 官方 md5 一致"的
  说法**已失效**，将来升级该库要重新打这个补丁。

## 11. 验证（第三轮）

| 验证 | 结果 |
|---|---|
| 计算样式快照（CDP，12 页 × 逐元素 40 项属性） | **12/12 页与改造前逐元素一致**（1593 个元素，0 处差异） |
| 交互回归（CDP） | **10/10 通过**：定价 Global/China 切换、app 认证侧栏可见、account 带真 key 显示账户面板（余额 "pro"）、upgrade-success 徽章 "Pro · $79/mo" |
| CSP 违规 | 所有页面 **0 违规**（script-src 与 style-src 都已无 `'unsafe-inline'`） |
| 二维码（canvas + 强制表格两条渲染路径） | 截图经 OpenCV 反解 → 与原串**逐字一致**；0 违规 |
| 静态不变式 | `scripts/csp_audit.py` 现在同时检查"可执行内联脚本 / 内联事件 / 内联样式"，任一 > 0 即退出码 1；CI 的该步骤自动挡住回归 |

## 12. 第三轮备份与回滚

| 内容 | 备份 |
|---|---|
| 改样式前 | `/opt/vibedollar-ops/backups/site.bak_20260911_135013.tar.gz` |
| 第三轮多次部署 | `site.bak_20260911_140847 / 141052 / 141500 / 142211 / 142631.tar.gz` |
| CSP 片段（第二轮） | `/opt/vibedollar-ops/backups/vibedollar-security-headers.conf.bak_20260911_135415` |

```bash
sudo tar -xzf /opt/vibedollar-ops/backups/site.bak_20260911_135013.tar.gz -C /opt/vibedollar
# 并把 CSP 片段里的 style-src 改回 'self' 'unsafe-inline' 后 nginx -t && systemctl reload nginx
```