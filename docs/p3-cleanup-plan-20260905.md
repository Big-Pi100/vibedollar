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
| 1b | node_modules — social-image-gen/ | social-image-gen/ | **~49MB** | ⚠️ **不可 npm ci 重建**（目录无 package.json；依赖 playwright-core 为裸装）——**需先补 package.json 或确认该渲染器停用** |
| 2 | .pyc 缓存 | 全仓（42 个）| ~1MB | ✅ Python 自动再生 |
| 3 | __pycache__/ | 全仓 | 小 | ✅ 自动再生 |
| 4 | .pytest_cache | 根 | 小 | ✅ pytest 重建 |

**依赖实证**：common/package.json + package-lock.json **tracked**（含 @chenglou/pretext + @napi-rs/canvas）；social-image-gen/ 无 package 清单（仅 1 个 tracked cjs + 裸装 node_modules，需 playwright-core 而 common 不含——故其 node_modules **删除后 full-render-vibedollar.cjs 不可运行**）。

### 🟡 L2 本地——需确认后删（有 git 历史可恢复）

| # | 项 | 位置 | 说明 |
|---|---|---|---|
| 5 | _tools/（我的分析暂存）| 根 | 本会话临时工具——确认后删 |
| 6 | AGENTS.md/CLAUDE.md/.claude/ | 根 | gitnexus 生成（AGENTS=CLAUDE 字节相同）——确认不需要后删 |
| 7 | .gitnexus/ | 根 | gitnexus 索引缓存——重建即可 |
| 8 | docs/llm-frontend-refactor-design.md + phase3-backend-de-llm-plan.md | docs/ | **已确认归档**（内容并入整合架构文档）——git rm 到 archive/ 或删除 |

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
Step 1 本地 L1（零风险部分）:
  rm -rf social-pipeline/common/node_modules          # 可 npm ci 重建
  find . -name '*.pyc' -delete + 清 __pycache__
  → 验证: git status 无变化（全 untracked——不影响 git）
  → social-image-gen/node_modules 暂不动（不可重建——见决策点 6）

Step 2 服务器 S1（先备份后删）:
  cd /opt/vibedollar && tar czf backup/p3-20260905-codebak.tgz <83 个 .bak 清单>
  rm <83 .bak> + data/*.db.bak-* + knowledge.bak-* + site.bak + vibedollar.db
  → 验证: 生产服务无影响（systemctl status mcp-server/v3-backend active）
  → 验证: 磁盘释放（df -h）

Step 3 本地 L2 + 服务器 S2（需你确认项）:
  本地: _tools/ + AGENTS/CLAUDE/.claude/.gitnexus + 2 份 docs 归档
  服务器: 根散落 5 临时脚本 + 旧 backfill_sd_json/pipeline.py/mcp_server.py v1 清理
  → 每项独立确认

Step 4 服务器 data/backups 保留策略（建议）:
  保留最近 7 份 .dump（约 459MB→~300MB），更旧移 backup/p3 或删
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

## 四、预计释放

- 本地：~87MB（node_modules 86 + pyc 1）
- 服务器：~100MB（.bak 85 + knowledge/site bak 14 + 临时脚本）——不含 backups 策略（另 ~160MB 若收紧保留）

---

## 五、待你确认的决策点

1. **L2-8（2 份 docs 归档）**：直接删 or git mv 到 docs/archive/？
2. **L2-6（AGENTS/CLAUDE/.claude——gitnexus 生成）**：删 or 保留（gitnexus 问答入口）？
3. **S2-13/14/15（服务器根散落旧文件）**：是否清理（需先确认 internal_api 无引用）？
4. **S2-16（PG dump 保留策略）**：保留 7 份 or 当前全部保留？
5. 执行方式：我逐项执行（每步验证）or 你手动跑？
6. **social-image-gen/ node_modules（49MB）**：该目录无 package.json 且依赖 playwright-core——删后 full-render-vibedollar.cjs 不可运行。
   选项：① 先补 package.json（列出 pretext/canvas/playwright-core 版本）再删（可重建）② 确认该渲染器已停用→直接删 ③ 保留不动
