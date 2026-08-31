# 首页被 Blog 内容覆盖事故报告（2026-08-31）

## 事故概要

| 项 | 值 |
|---|---|
| **现象** | `https://vibedollar.net/` 首页显示 Blog 页面内容（title=Blog — vibedollar，canonical=/blog/） |
| **影响范围** | 公网首页（/）——从 **2026-08-31 01:46** 起持续至 **11:05 发现**（约 9.5 小时） |
| **发现途径** | **人工发现**（用户报告）——巡检无站点首页健康项，9.5h 无人知（监控盲区 = 事故第二根因） |
| **严重度** | 高（站点门面错误——SEO/转化受损） |
| **状态** | ✅ 已恢复（11:08） |

## 根因（部署命令失误——非管线代码）

**执行者**：竞品页迁移部署（营销自动化管线 P2 部署环节，我执行的 scp）

**错误命令**（01:46）：

```bash
scp /e/vibedollar/site/blog/index.html /e/vibedollar/site/sitemap.xml \
    vibedollar:/opt/vibedollar/site/          # ← 目标目录写错！
```

- `blog/index.html` 的目标目录写成 `site/`（**首页位置**）而非 `site/blog/`
- 结果：**首页 `site/index.html` 被 blog 列表内容覆盖**（6702B blog 版）
- `sitemap.xml` 目标正确（site/sitemap.xml——正常）

**后续盲区**（01:48）：我"重传 blog/index.html"时目标路径正确（`site/blog/index.html`），且部署后验证只检查了：
- ✅ blog/index.html 含新竞品页（通过）
- ❌ **没有检查 site/index.html 是否被破坏**——首页损坏未被发现

## 证据链

| 证据 | 值 |
|---|---|
| VPS `site/index.html` 时间戳 | Aug 31 **01:46**（事故时刻） |
| VPS `site/index.html` 大小 | **6702B**（= blog/index.html 完全相同） |
| VPS `site/index.html` 内容 | Blog 版（title=Blog — vibedollar） |
| 本地 `site/index.html`（git HEAD）| 16041B 正确首页（title=vibedollar \| Find customers...） |

## 修复（已执行）

1. 本地正确首页 → scp 恢复 VPS `site/index.html`
2. md5 校验：本地 = VPS = `441403e89aff75238a814fa7729f5496` ✓
3. 公网验证：首页 title/hero 正确 ✓ + blog 页正常 ✓ + sitemap 200 ✓

## 防复发（Review 强化 4 点 — 2026-08-31 已实施）

| # | 措施 | 状态 |
|---|---|---|
| 1 | **巡检加站点首页健康**（ops_check `site.home_ok`——首页 title 含 "Find customers" 巡检——inspect 报告 🔴 告警）——监控盲区消除 | ✅ 已实施（待部署 VPS） |
| 2 | **部署前 tar 备份**（deploy_site.sh 内置 `site.bak_${TS}.tar.gz`——nginx 备份同先例）| ✅ 已实施 |
| 3 | **部署脚本固化**（`scripts/deploy_site.sh`——逐文件指定目标路径 + 上传后 md5 校验 + 公网冒烟——替换手写 scp）| ✅ 已实施 |
| 4 | **B2 部署衔接**（content_publisher 部署环节标注"部署后必跑 deploy_site.sh 冒烟"）| ✅ 文档标注 |

## 结论

**事故 = 部署命令目标路径错误（人为失误）+ 部署后验证盲区 + 巡检无站点健康项（监控盲区）**——营销管线代码本身无问题（A1/A2/B1/gen 脚本均未触碰 site/index.html）。根因是**部署执行环节**，已通过恢复 + 校验 + 巡检 + 部署脚本四层闭环防复发。
