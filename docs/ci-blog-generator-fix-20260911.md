# CI 部署修复 + blog 目录页生成器改造 + 公网模板页下线 (2026-09-11)

> 起因: 排查"GitHub Actions 部署五天没动静"时发现三件互相独立的事:
> ① 首页完整性断言引用的文案已被改稿, 断言**每次都失败** → 部署在 SSH 之前就中止;
> ② `gen_blog_index.py`(营销发布链的第一环)会把成品目录页重写成旧版页面, 且服务器上缺这个文件;
> ③ 生成器输入模板 `index.template.html` 一直公网可达。
> 本文记录三者的处置、验证与回滚。

## 1. 为什么 CI 没在部署

`.github/workflows/deploy.yml` 的 "Verify homepage integrity" 步骤原本断言:

```bash
grep -q 'Find the customers who are already looking for you' site/index.html
```

这句文案在后续改稿里被改写成了 `Find customers on Reddit who are already looking for you`
(现在只出现在 title / og:title / JSON-LD description 里), **正文里已经没有这个子串** →
`grep` 失败 → 步骤 `exit 1` → `Deploy to VPS (rsync)` 及其后的 SSH 步骤一步都不会执行。

与现场证据吻合: 5 天 `auth.log` 里 CI 私钥 **0 次**登录, `/opt/vibedollar/site` 的文件时间
全是人工部署时刻, CI key 从未出现在登录记录里。

### 修法: 断言结构, 不依赖会被改写的英文句子

```bash
grep -q 'data-i18n="hero.h1a"' site/index.html   # 产品 landing 的 hero i18n key
grep -q 'class="pitch-h"' site/index.html        # hero 标题元素
grep -q '/js/i18n-home.js' site/index.html       # 外置 i18n 脚本引用(CSP 外置改造的护栏)
grep -q 'Indie Hacker Revenue' && fail           # 反例: 案例库版首页
```

新增一步 **CSP 不变式**: `python scripts/csp_audit.py`(该脚本现在按**退出码**判定 ——
可执行内联 `<script>` > 0 就返回 1), 今后任何页面手写内联脚本都会在 CI 被拦下。

### 同时去掉 rsync 的 `--delete`

原 `ARGS: '-avz --delete'` 与营销发布链冲突: `content_publisher.py` 是**直接写**
`/opt/vibedollar/site/blog/<slug>/` 的, 而且**不做 git commit** → 带 `--delete` 的 CI rsync
会把"只存在于服务器"的文章删掉(与 2026-08-31 首页覆盖事故同一类)。改为 `-avz`,
代价是仓库里删掉的文件不会自动从服务器清掉(需要手工或单独步骤)。

**本地模拟**(用 Git bash 跑 CI 同款命令)结果: 首页 4 项断言全过、CSP 不变式 rc=0、
`gen_blog_index --site-dir site` rc=0 且不改动任何文件、`git status site/` 干净。

> 仍未确证的一环: GitHub Actions 是否会触发/是否被禁用 —— 本机无 GitHub 凭据(`gh` 未登录),
> 看不到 Actions 页面。本地模拟只能证明"步骤本身现在能过"。

## 2. blog 目录页生成器: 改成"补齐模式"

`scripts/gen_blog_index.py` 是营销发布链的第一环:

```
cron 06:00 marketing_flow.py → content_publisher.py(人工审批后 --publish)
    → 写 site/blog/<slug>/index.html
    → gen_blog_index.py → gen_sitemap.py → push_indexnow.py
```

老问题: 它**整页重写**成一份自带内联样式、纯英文、无站点 chrome 的旧版页面
(实测 5738B → 4703B, 差 146 行); 而线上 `site/blog/index.html` 早已是成品页,
卡片里的日期/分类还有人手工设定(例如 social-media 那条卡片写 August 30, 文章页里写 August 23)。
另外**服务器上根本没有这个脚本** → 这步一直失败(`content_publisher` 只记 `idx_fail` 不阻断),
所以"发新文 → 目录页自动更新"这条链是断的。

现在的行为(补齐模式):

1. 读现有 `site/blog/index.html`, 解析卡片区已列出的 slug
2. 扫描 `site/blog/<slug>/index.html`, 从文章页的
   `<p class="post-meta">August 27, 2026 · <a href="/blog/">Blog</a> · <span class="tag">demand data</span>`
   解析日期与分类(没有则退回文件 mtime / 分类留空)
3. **已有卡片一个字符都不动**(含缩进、手工日期); 只把缺失的按日期倒序插到正确位置
4. **无缺失 → 不写文件**(幂等); 找不到卡片容器或自检不过 → 报错退出, 不写
5. 行尾保持原文件风格(避免整页 CRLF/LF diff)

验证:

| 检查 | 结果 |
|---|---|
| 造一篇 "September 5, 2026 · guide" 的假文章后运行 | 补 1 张卡片、插到最前(日期倒序) |
| 去掉那张新卡片后与运行前对比 | **逐字一致**(最小 diff 证明) |
| 再跑一次 | 0 缺失 → 不写, 文件未变 |
| 真实仓库目录 | 0 缺失 → 不写, `git status` 干净 |
| 服务端(已同步 `/opt/vibedollar/scripts/gen_blog_index.py`) | `4 卡片 / 4 候选 / 0 缺失`, `site/blog/index.html` md5 `92cc283c…` 前后一致 |

## 3. 公网模板页下线

`/blog/reddit-customer-discovery-tools/index.template.html` 是 `scripts/gen_competitor_page.py`
的输入模板, 按 `docs/starter-reprice-runbook-20260910.md` 的口径"不该上站", 但一直公网可达
(重复内容页 + 模板外泄)。新增 nginx 规则:

> 2026-09-11 晚更新: 除了下面的 410 规则, 模板本身已**移出部署树**到
> `templates/competitor-page.template.html`（生成器默认路径、`sync_nav.py` 映射同步改），
> 服务器上的旧副本与它那份冗余 i18n JS 已删除。验证: 重新生成该对比页, 内容与线上**逐字一致**
> （只有行尾差异, 因本机 git `autocrlf` 与生成器文本模式写入的差别）；`/blog/…/` 200、
> `index.template.html` 410、冗余 `i18n-…-template.js` 404。

```nginx
location ~* /index\.template\.html$ { return 410; }
```

放在 `.html` 正则**之前**(否则会被 `location ~* \.(html?|txt|xml)$` 先匹配)。
410 Gone 是"永久移除"的明确信号; 文件保留在磁盘上, 生成器照常可用。

验证: 该 URL 现在 `410 Gone`; 同目录文章页 `/blog/reddit-customer-discovery-tools/`、
`/blog/`、`/index.html`、`/404.html` 以及新外置的 `i18n-blog-…-template.js` 全部 200。

> 备注: 该模板文件仍在仓库 `site/` 下 → CI rsync 每次都会把它再传上服务器,
> 所以"从部署树里挪走"(比如移到 `templates/` 并改 `gen_competitor_page.py` 默认路径)
> 才是更彻底的收尾; 本次只做公网不可达。`sync_nav.py` 里的 `ACTIVE[...]` 也引用了这个路径,
> 挪动时要一并改。

## 4. 备份与回滚

| 改动 | 备份 |
|---|---|
| nginx vhost(410 规则) | `/opt/vibedollar-ops/backups/vibedollar.nginx.bak_20260911_132457` |

```bash
# 回滚 410 规则
sudo cp /opt/vibedollar-ops/backups/vibedollar.nginx.bak_20260911_132457 \
        /etc/nginx/sites-enabled/vibedollar
sudo nginx -t && sudo systemctl reload nginx

# 回滚服务器上的生成器(旧的已不在服务器上, 从 git 取上一版即可)
git show HEAD~1:scripts/gen_blog_index.py > /tmp/gen_blog_index.py   # 注意: 上一版是"整页重写"版
```

CI 侧回滚 = `git revert` 对应提交(`deploy.yml` 的断言/CSP 步骤/去掉 `--delete`)。

## 5. 相关文件

- `.github/workflows/deploy.yml`(断言改结构标记 + CSP 不变式步骤 + 去掉 `--delete`)
- `scripts/gen_blog_index.py`(补齐模式重写) / `scripts/csp_audit.py`(改为退出码判定)
- `site/deploy/vibedollar.nginx.conf`(410 规则)
- 服务器: `/opt/vibedollar/scripts/gen_blog_index.py`(新同步, 7748B)


## 6. 事后验证: CI 确实活了（2026-09-11 13:26 / 13:29 两次运行）

修复推送后，工作流被 `site/**` 与 `pipeline/geo_site_generator.py` 的 paths 命中并**真的跑了**：

| 证据 | 内容 |
|---|---|
| SSH 登录 | 13:26:51 / 13:26:54 / 13:26:59 来自 `52.225.29.97`；13:29:56 / 13:30:02 来自 `64.236.141.199`（GitHub runner 段），指纹均为 CI 私钥 `dmIzZ6…` |
| 站点 rsync | `/opt/vibedollar/site` 文件时间刷新为 13:26 / 13:29 |
| 内容一致性 | `site/blog/index.html` md5 `92cc283c69a4d024288b6481e6e9ea4a`、`site/index.html` md5 `2e58e53ed9893cb47b59a67422af1b27` —— **与本地仓库逐字一致**（生成步骤没有改动成品页 → 补齐模式与 geo 生成器都如预期） |
| 公网复核 | `/`、`/blog/`、`/js/i18n-home.js`、`/sitemap.xml` 200；`/cases/`、`/tools/`、`/channels/` 404；模板页 `410 Gone`；HSTS/CSP/XFO 头仍在 |

### 第一次成功运行暴露的尾巴: 空的 `cases/` 目录 → 403

CI 跑通后 `/cases/` 从 404 变成 **403**：`geo_site_generator.generate_all()` 里
`cases_dir = SITE_DIR / "cases"; cases_dir.mkdir(...)` 是**无条件**执行的，案例库下线后
CI 仍会生成一个空目录并 rsync 上站（空目录没有 index → nginx 403）。

- 根因修复: `mkdir` 收进 `if CASE_LIBRARY_ENABLED:` 分支；沙盒验证 `cases/`、`tools/` 不再被创建，
  且 `sitemap.xml`/`robots.txt`/`llms.txt` 与仓库版本逐字一致
- 现场清理: 服务器上删除那个空目录（确认 0 文件后 `rmdir`）→ `/cases/`、`/cases`、`/tools/`、`/channels/` 全部回到 404
- 第二次 CI 运行（13:29）验证: `cases/` **没有被重新生成**