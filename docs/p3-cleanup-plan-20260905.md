# P3 清理执行方案：生成物/垃圾（2026-09-05）

> 前置：P0-P2 + V1链 + 遗漏批1+2 已完成（16 文件删除验证无误删）。
> P3 = 纯垃圾/生成物清理——**不涉及任何 .py 代码**——风险最低一级。
> 原则：只删可再生的（node_modules/pyc）与有备份的（.bak/.dump 保留策略）；生产库/配置绝不碰。

---

## 一、清理项清单（本地 + 服务器，按安全度排序）

### 🟢 L1 本地——可再生/缓存（零风险，立即可做）

| # | 项 | 位置 | 体积 | 可再生性 |
|---|---|---|---|---|
| 1a | node_modules — common/ | social-pipeline/common/ | **~37MB** | ✅ `npm ci` 可重建（package.json+lock **tracked**——pretext/@napi-rs/canvas）|
| 1b | node_modules — social-image-gen/ | social-image-gen/ | **~49MB** | ⚠️ **不可 npm ci 重建**（目录无 package.json；依赖 playwright-core 为裸装）——**✅ 用户决策：保留不动**（选项③）|
| 2 | .pyc 缓存 | 全仓（42 个）| ~1MB | ✅ Python 自动再生 |
| 3 | __pycache__/ | 全仓 | 小 | ✅ 自动再生 |
| 4 | .pytest_cache | 根 | 小 | ✅ pytest 重建 |

**依赖实证**：common/package.json + package-lock.json **tracked**（含 @chenglou/pretext + @napi-rs/canvas）；social-image-gen/ 无 package 清单（仅 1 个 tracked cjs + 裸装 node_modules，需 playwright-core 而 common 不含——故其 node_modules **删除后 full-render-vibedollar.cjs 不可运行**）。**决策：social-image-gen 保留（含 node_modules——渲染器闲置但保留）**。

### 🟡 L2 本地——决策后清理

| # | 项 | 位置 | 说明 |
|---|---|---|---|
| 5 | _tools/（我的分析暂存）| 根 | 本会话临时工具——待决策 |
| 6 | AGENTS.md/CLAUDE.md/.claude/ | 根 | ✅ **保留**（gitnexus 问答入口——用户决策）|
| 7 | .gitnexus/ | 根 | gitnexus 索引缓存——保留（随 #6）|
| 8 | docs/llm-frontend-refactor-design.md + phase3-backend-de-llm-plan.md | docs/ | ✅ **git mv 到 docs/archive/**（用户决策——内容已并入整合架构文档）|

### 🟢 S1 服务器——.bak 备份文件（83 个，先备份后删）

| # | 项 | 位置 | 体积 |
|---|---|---|---|
| 9 | .bak/.bak-* 代码备份 | /opt/vibedollar/ + vibedollar_v2/ + pipeline/ | ~2MB（代码小文件）|
| 10 | .db.bak-* 数据库旧备份 | data/ | ~85MB（mcp_store.bak-preupgrade 51M + posts.bak 24M + v3switch 9.4M + 小件）|
| 11 | knowledge.bak-* ×2 + site.bak | 根 | ~14MB |
| 12 | vibedollar.db（0 字节空文件）| 根 | 0 |

**处理**：先 tar 到 `/opt/vibedollar/backup/p3-20260905/` 再删——**保底可恢复**。

### 🟡 S2 服务器——需甄别（不直接删）

| # | 项 | 位置 | 说明 |
|---|---|---|---|
| 13 | 根散落 _kw_full.py/_opt_check345.py 等 5 个临时脚本 | /opt/vibedollar/ | 一次性调试脚本——确认无 cron 后归档 |
| 14 | 根 backfill_sd_json.py / pipeline.py（旧）| /opt/vibedollar/ | 服务器有本地已删的旧版（6e7e349 删了本地根版）——需确认服务器侧是否还被引用（internal_api?）|
| 15 | 根 mcp_server.py（v1 废弃——服务器仍留?）| /opt/vibedollar/ | 本地已删（6e7e349）——服务器对应物需同步清 |
| 16 | data/backups/ PG dump | data/backups/ | **459MB——是 pg_backup.sh 每日备份——非垃圾**——建议只设保留策略（保留最近 7 份，删更旧）|
| 17 | __pycache__ 14 个 | 服务器 | 自动再生 |
| 18 | marketing/（7.8MB——本地无）| 根 | 营销运营数据（flow.log/competitor-pricing 等）——**保留**（营销系统在用）|

### 🔴 绝不删（生产）
- data/mcp_store.db（251MB 生产主库）/ posts.db（45MB）/ geo_store.db
- vibedollar_v2/mcp_server.py + v3_scheduler.py + pipeline/*（生产代码）
- internal_api.py / mailer.py / creem_payment/ / payment/ / site/（生产）
- /opt/vibedollar/backup/vps-drift-20260905/（P1 漂移保底——保留）
- knowledge/ + knowledge 备份在 S1 处理前保留

---

## 二、执行顺序与验证

```
Step 1 本地 L1（common node_modules + 缓存——social-image-gen 保留）:
  rm -rf social-pipeline/common/node_modules          # 可 npm ci 重建
  find . -name '*.pyc' -delete + 清 __pycache__
  → 验证: git status 无变化（全 untracked——不影响 git）

Step 1b 本地 L2-8（git mv 归档 2 份 docs）:
  git mv docs/llm-frontend-refactor-design.md docs/archive/
  git mv docs/phase3-backend-de-llm-plan.md docs/archive/
  → 验证: 整合架构文档 §9 索引已指向 archive 位置

Step 2 服务器 S1（先备份后删）:
  cd /opt/vibedollar && tar czf backup/p3-20260905-codebak.tgz <83 个 .bak 清单>
  rm <83 .bak> + data/*.db.bak-* + knowledge.bak-* + site.bak + vibedollar.db
  → 验证: 生产服务无影响（systemctl status mcp-server/v3-backend active）
  → 验证: 磁盘释放（df -h）

Step 3 服务器 S2（决策项——先 tar 后删）:
  根散落 5 临时脚本（_kw_full/_opt_check345/_real_customers/_recover345/_rollback_check）
  + 旧 backfill_sd_json.py/pipeline.py/mcp_server.py v1
  → 先 tar 到 backup/p3-20260905-srv2/ → 删前 grep internal_api 引用确认
  → 每项独立验证

Step 4 服务器 PG dump 保留策略（决策：7 份）:
  保留最近 7 份 .dump（约 300MB），更旧移 backup/p3 或删
  → 与 pg_backup.sh 滚动逻辑核对（若脚本自带保留则不动）
```

---

## 三、风险与回滚

| 风险 | 缓解 |
|---|---|
| node_modules 删错（有未提交依赖变更）| 先 `git status social-pipeline/` 确认无未提交 package 变更 |
| .bak 误删需要回滚 | 全部先 tar 到 backup/p3-20260905/ |
| PG dump 保留策略误删 | 只删 >7 天旧 dump；pg_backup.sh 每日 03:00 可再生 |
| 服务器根旧 py（#14/15）被 internal_api 引用 | 删前 grep internal_api.py 引用——确认无 import |
| 磁盘估算 | 本地释放 ~87MB + 服务器释放 ~100MB（.bak+dumps 策略）|

---

## 四、预计释放（按决策修正）

- 本地：~38MB（common node_modules 37 + pyc 1——**social-image-gen 49MB 保留不释放**）
- 服务器：~100MB（.bak 85 + knowledge/site bak 14 + 临时脚本——S2 决策项先 tar 后删）
- PG dump 策略：459MB → 保留 7 份约 ~300MB（释放 ~160MB）

---

## 五、决策记录（用户拍板 2026-09-05——先记录，执行待后续指示）

| # | 决策项 | 结论 | 执行状态 |
|---|---|---|---|
| 1 | L2-8 2 份 docs 归档 | ✅ **git mv 到 docs/archive/**（llm-frontend-refactor-design.md + phase3-backend-de-llm-plan.md——内容已并入整合架构文档）| ⬜ 待执行 |
| 2 | L2-6 gitnexus 产物 | ✅ **保留**（AGENTS.md/CLAUDE.md/.claude/——gitnexus 问答入口）| — 不执行 |
| 3 | S2-13/14/15 服务器根散落旧文件 | ✅ **先 tar 备份后删**（5 临时脚本 + 旧 backfill_sd_json/pipeline.py/mcp_server.py v1——删前 grep internal_api 引用）| ⬜ 待执行 |
| 4 | S2-16 PG dump 保留策略 | ✅ **保留最近 7 份**（更旧移 backup/p3 或删——与 pg_backup.sh 滚动核对）| ⬜ 待执行 |
| 5 | 执行方式 | ⏳ 未答——待用户指示（逐项执行 or 手动）| — |
| 6 | social-image-gen/ node_modules（49MB）| ✅ **保留不动**（选项③——渲染器 08-16 后闲置但保留）| — 不执行 |

> 注：决策 1/3/4 已确认方向——实际文件操作待执行指示（与"只更新文档"模式一致）。
