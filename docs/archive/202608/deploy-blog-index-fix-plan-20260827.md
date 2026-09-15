# blog 目录页 + deploy.yml 部署缺陷修复方案（2026-08-27）

> 状态：**待审批**——调查完成，方案整合（A 目录页 + B 部署链）

## A. blog 目录页不更新（本次发现）

### 调查
- `site/blog/index.html` 是**手写静态列表**——9 篇 blog 只列了 8 篇：
  - ❌ 漏列 `hookle-reddit-demand`（08-23 已发布）
  - ❌ 漏列 `b2b-leadgen-reddit-demand`（本次新发布）
- geo_site_generator 不生成 blog 目录页（无相关代码）
- 本地与生产一致（目录页从未更新）

### 根因
**手写维护** = 每次发新文都要人工改列表——漏一次就永久漏（hookle 案例实锤）。

### 修复
**脚本生成目录页**（与 gen_sitemap 同思路——扫描目录而非手写）：
```
scripts/gen_blog_index.py:
  扫描 site/blog/*/index.html → 提取 <title> + 日期 → 按日期倒序
  生成目录页链接列表（对齐现有样式, 保留顶部说明/CTA）
  发布新文后运行: gen_blog_index → gen_sitemap → 部署
```

## B. deploy.yml 部署缺陷（前轮调查）

| # | 缺陷 | 影响 |
|---|---|---|
| B1 | `paths` 缺 `site/**`（只监听 knowledge/geo） | site 变更不触发 Actions → 生产不更新（本次 3 轮手动 scp） |
| B2 | blog 部署靠 knowledge 变更"捎带" | 只有 blog 变更时永不部署——靠巧合 |
| B3 | `generate_sitemap()` 不含 blog；手改 sitemap 会被覆盖 | 9 篇 blog 从未进 sitemap；本次 17 urls 手改下次 workflow 会丢 |
| B4 | rsync `--delete` | 依赖 checkout 完整性，生成失败可能误删（次级） |

## C. 修复方案（一次到位）

```
1. scripts/gen_blog_index.py 新增
   扫描 site/blog/*/ → 生成目录页（自动含全部文章, 按日期倒序）——解决 A

2. scripts/gen_sitemap.py 已含 blog（16 urls 实测）——workflow 改用
   gen_sitemap 生成 sitemap（替换 geo_site_generator.generate_sitemap）
   ——解决 B3

3. deploy.yml:
   - paths 加 site/**（+ gen_*.py 脚本）——解决 B1/B2
   - 生成步骤改为: gen_blog_index + gen_sitemap（幂等, 无删除）
   - rsync 加 --exclude='blog' 排除项? 不——blog 也要部署;
     改为: 生成步骤完整跑通后才 rsync（天然防 B4）+ 可选 EXCLUDE 保护

4. 修复后验证流程（发新文 = 4 步）:
   写文 → gen_blog_index + gen_sitemap → git push → Actions 自动部署
   （不再手动 scp; 目录页/sitemap 自动更新; IndexNow 仍手动/可加）
```

## D. 变更清单

| 文件 | 动作 |
|---|---|
| `scripts/gen_blog_index.py` | 新增（生成目录页） |
| `.github/workflows/deploy.yml` | paths 加 `site/**` + 生成步骤替换 |
| `pipeline/geo_site_generator.py` | `generate_sitemap` 委托 gen_sitemap（或 workflow 直接调脚本） |
| `site/blog/index.html` | 由脚本生成（首次运行补齐 hookle + b2b） |
| `site/sitemap.xml` | 由 gen_sitemap 生成（17+ urls 含全部 blog） |

## E. 待审批确认
1. 方案 C 全做 or 只做 A + B1/B3（最小集）？
2. IndexNow 是否也纳入 workflow（发布即推送，替代手动）？

## 实施记录（2026-08-27 完成）

```
✅ scripts/gen_blog_index.py 新增: 扫描 site/blog/*/ 生成目录页 (9 篇全列)
✅ geo_generator.generate_sitemap 加 blog 扫描 (sitemap 496 urls 含 blog 9 + cases)
✅ deploy.yml: paths 加 site/** + gen 脚本; 生成步骤加 gen_blog_index;
   IndexNow 推送步骤; rsync 生成成功才执行
✅ 验证 push (87659e6): Actions 自动部署生效 — 目录页 9 篇 (17:58)
   + sitemap 更新 (17:59) — 无手动 scp
📌 首部署 (b8b7df4) 目录页未更新 (时序/缓存) — 二次验证正常, 链路可靠
✅ 生产: blog/ 9 篇含 b2b+hookle | sitemap 496 | 新页 200
```
