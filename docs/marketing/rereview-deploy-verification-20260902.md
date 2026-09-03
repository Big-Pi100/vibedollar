# 二次审查修复 VPS 部署验证清单（2026-09-02 — commit e8ad9ac）

> **背景**: 系统二次完整审查（workflow 8 agents——system-rereview-20260902.md）
> 81 项发现——P0/P1/P2/P3 择要共 19 项代码修复已提交 e8ad9ac（本地 18 文件
> py_compile 全过 + AST 无真 NameError）。本清单 = VPS 部署 + 逐项真实验证。
> **依赖序**: 先表结构（bounce_suppress）→ 主程序（word_pool/feedback）→
> 营销脚本 → 编排/巡检 → 运行态验证。

## 〇、改动清单（e8ad9ac — 19 文件）

| 类别 | 文件 | 修复 |
|---|---|---|
| 表结构 | `scripts/marketing_db.py` | bounce_suppress 表 + is_bounced/add_bounce |
| 主程序 | `vibedollar_v2/pipeline/word_pool.py` | R-5 monitor 词纳入取词源/ref |
| 主程序 | `vibedollar_v2/pipeline/feedback.py` | R-21 decide_sub status 过滤 |
| 触达链 | `scripts/followup_sender.py` | R-10 from_addr / R-11 replied 回写 / R-12 退订识别 |
| 触达链 | `scripts/outreach_mail.py`（无改动——只读验证）| — |
| 触达链 | `scripts/mail_sender.py` | R-6 bounced 排除 / R-13 同地址去重 / R-19 updated_at |
| 退信链 | `scripts/ops/fetch_inbound.py` | R-6 写 bounce_suppress |
| 选材链 | `scripts/sub_selector.py` | R-1 sub_id 限定 ×5 / R-3 前缀匹配 / R-6 bounced 排除 |
| 内容链 | `scripts/content_publisher.py` | R-4 body 过滤 |
| 内容链 | `scripts/content_planner.py` | R-7 新建只查 cold |
| 订阅链 | `scripts/sub_operator.py` | R-14 已发送流行 / json_extract |
| 订阅链 | `scripts/casebase_launcher.py` | R-15 社媒-only 不注册 cold |
| 工具 | `scripts/casebase_url_fill.py` | R-20 url_source 标记 |
| 反馈 | `scripts/feedback_loop.py` | R-16 D2/D4 只计 replied/followed |
| 巡检 | `scripts/ops/mkt_check.py` | R-2 closed 语义 / R-8 18 号 pool_replenish |
| 巡检 | `scripts/ops/ops_check.py` | R-18 动态日期 |
| 复核 | `scripts/a1_judge_audit.py` | P3 docstring |
| 补给 | `scripts/expand_post_store.py` | R-8 失败非零退出 |
| 判真 | `scripts/lead_judge_sync.py` | P3 采样当日窗口 |

---

## 一、部署前（本地已验证）

- [x] 18 文件 py_compile 全过
- [x] AST 全局名检查无真 NameError
- [x] git 提交 e8ad9ac

## 二、VPS 部署步骤（依赖序）

### 步骤 1：同步代码（先主程序后营销脚本）

```bash
cd /opt/vibedollar && git pull origin main
# 确认文件到 VPS:
grep -c "bounce_suppress" /opt/vibedollar/scripts/marketing_db.py      # 应 ≥1
grep -c "status IN ('active','monitor')" /opt/vibedollar/vibedollar_v2/pipeline/word_pool.py  # 应 ≥1
```

### 步骤 2：建表 bounce_suppress（营销 db）

```bash
cd /opt/vibedollar
venv/bin/python -c "import sys; sys.path.insert(0,'scripts'); import marketing_db; marketing_db.init_db(); print('tables ok')"
venv/bin/python - <<'PY'
import sqlite3
c = sqlite3.connect("/opt/vibedollar/marketing/marketing.db")
cols = [r[1] for r in c.execute("PRAGMA table_info(bounce_suppress)").fetchall()]
print("bounce_suppress cols:", cols)
c.close()
PY
```
**预期**：bounce_suppress 表存在（email/first_bounced_at/last_bounced_at/bounce_count/source）。

### 步骤 3：主程序侧重启（word_pool/feedback — R-5/R-21）⚠️ 需用户确认

```bash
# 改动: 取词源纳入 monitor + decide_sub status 过滤
sudo systemctl restart <v3-backend/scheduler unit>   # 用户确认 unit
# 重启后验证 (手动触发 daily 段或直接调函数):
venv/bin/python - <<'PY'
from vibedollar_v2.pipeline import word_pool, feedback
# R-5: monitor 词应仍可取 (若有 monitor 词)
kws = word_pool.get_product_kws(1, limit=5)  # 任一 product_id
print("get_product_kws sample:", kws[:3])
# R-21: decide_sub 只返回 active 词
r = feedback.decide_sub()
print("decide_sub keys:", list(r.keys()) if isinstance(r, dict) else type(r))
PY
```

### 步骤 4：退信黑名单闭环验证（R-6）

```bash
# ① 表函数可用:
venv/bin/python - <<'PY'
import sys; sys.path.insert(0, "/opt/vibedollar/scripts")
from marketing_db import is_bounced, add_bounce
print("is_bounced(空):", is_bounced("nonexist@test.com"))  # False
add_bounce("test-bounce@example.com", source="manual-test")
print("is_bounced(测试):", is_bounced("test-bounce@example.com"))  # True
# 清理测试行:
import sqlite3
c = sqlite3.connect("/opt/vibedollar/marketing/marketing.db")
c.execute("DELETE FROM bounce_suppress WHERE email='test-bounce@example.com'")
c.commit(); c.close()
PY
# ② fetch_inbound 跑一轮 (等真实退信或确认逻辑加载):
venv/bin/python scripts/ops/fetch_inbound.py 2>&1 | tail -3
```

### 步骤 5：A1 选材验证（R-1/R-3/R-6 — sub_selector）

```bash
venv/bin/python scripts/sub_selector.py --dry-run --limit 20 2>&1 | head -30
# 预期: 无 'replied 回写' 相关报错; 邮箱查询走前缀匹配 (无 '无官网邮箱' 误报
#   当 subscriptions 有该产品行时); 若黑名单命中会显示 '退信黑名单'
# 真实跑单 sub (观察状态流转 sub_id 限定不误伤):
venv/bin/python scripts/sub_selector.py --sub <某 cold sub> --limit 20 2>&1 | tail -15
```

### 步骤 6：B3 跟进链验证（R-10/R-11/R-12 — followup_sender）

```bash
# ① R-10: --send 不再 TypeError (需一已审跟进草稿 — 无则用 dry 验证签名):
venv/bin/python - <<'PY'
import inspect, sys
sys.path.insert(0, "/opt/vibedollar/scripts")
from outreach_mail import send
sig = inspect.signature(send)
print("send 签名:", sig)  # 应含 from_addr 非 sender
PY
# ② R-11/R-12 逻辑 (等真实 inbound 回复或 code review 确认):
#    --process 处理真实 Re: 回复 → 原 sent 邮件应转 replied
#    含 unsubscribe 词 → stop_contact 写入 + 邮件关停
```

### 步骤 7：B1 发送链验证（R-13/R-19 — mail_sender）

```bash
venv/bin/python scripts/mail_sender.py --dry-run 2>&1 | head -20
# 预期: 配额按 updated_at (发送时刻) 统计 — 同地址历史去重/黑名单排除生效
#   (有 approved 待发时看跳过理由)
```

### 步骤 8：内容链验证（R-4/R-7 — content_publisher/content_planner）

```bash
# R-4: content_publisher 只处理 title-only 草稿 (有 body 的待审稿不再重生成)
venv/bin/python scripts/content_publisher.py --dry-run 2>&1 | head -10
#   预期: 已生成正文的 draft 不再出现在待生成列表 (如有)
# R-7: content_planner 新建只查 cold
venv/bin/python scripts/content_planner.py --dry-run 2>&1 | head -10
```

### 步骤 9：订阅链验证（R-14/R-15）

```bash
# R-14: B4 cold 退订判定 (dry-run 看逻辑):
venv/bin/python scripts/sub_operator.py --unsubscribe --dry-run 2>&1 | head -20
# 预期: 不再因最新 draft 行压制释放 — 显示基于 sent/replied/closed 的判定
# R-15: launcher 社媒-only 不注册 cold:
venv/bin/python scripts/casebase_launcher.py --dry-run --n=3 2>&1 | head -15
# 预期: 仅社媒案例显示 '仅社媒无邮箱 — 不订阅' (若探测到)
```

### 步骤 10：巡检/反馈验证（R-2/R-8/R-16/R-18）

```bash
venv/bin/python scripts/ops/mkt_check.py 2>&1 | tail -1
# 预期 JSON: judge_sync 含 closed; pool_replenish 字段在 (18 号); 无新异常
venv/bin/python scripts/ops/ops_check.py 2>&1 | tail -1
# 预期: biz.users_today 等为今日动态值 (非 2026-08-22)
venv/bin/python scripts/feedback_loop.py --dry-run 2>&1 | head -15
# 预期: D2 聚合含 followed 语义; D4 只 replied/followed
```

### 步骤 11：C1 编排全链冒烟（含判真同步/补给）

```bash
venv/bin/python scripts/marketing_flow.py --stage all --dry-run
# 预期: 阶段 3/4/5/6 — stage_3 前置 judge_sync + A1 + A2 + 内容链
venv/bin/python scripts/marketing_flow.py --stage 6 2>&1 | tail -5
# 预期: L1 注册守护成功退出码 0 (expand --register-only 失败>0 时非零 — R-8)
```

---

## 三、验证矩阵（汇总）

| 修复 | 验证命令 | 通过标准 |
|---|---|---|
| R-5/R-21 | 步骤 3 函数调用 | monitor 词可取 + decide_sub 只 active |
| R-6 | 步骤 4 is_bounced/add_bounce | 表函数正确 + fetch 加载 |
| R-1/R-3 | 步骤 5 sub_selector | 无报错 + 邮箱前缀命中 + 状态流转不误伤 |
| R-10 | 步骤 6 签名 | send 签名含 from_addr |
| R-11/R-12 | 步骤 6 真实回复 | 原邮件转 replied + 退订写 stop_contact |
| R-13/R-19 | 步骤 7 mail_sender | 配额 updated_at + 同地址去重 |
| R-4/R-7 | 步骤 8 内容链 | body 稿不重生成 + 新建只 cold |
| R-14/R-15 | 步骤 9 订阅链 | B4 判定正确 + launcher 社媒不占 cold |
| R-2/R-8 | 步骤 10 mkt_check | judge_sync.closed + pool_replenish 在 |
| R-16/R-18 | 步骤 10 feedback/ops_check | D4 只 replied + 动态日期 |
| 全链 | 步骤 11 C1 | 3/4/5/6 dry-run + stage_6 退出码 |

## 四、回滚

- **营销脚本**：e8ad9ac 之前 = 4b485f2（git revert 或 checkout 单文件）
- **主程序**：word_pool/feedback 改动独立小——revert + 重启
- **bounce_suppress 表**：DROP TABLE 不影响旧逻辑（is_bounced/add_bounce 仅新路径调用）
- **表结构向后兼容**：所有新列/新表幂等——旧代码不读新列不崩

## 五、风险与观察点（2026-09-03 状态刷新）

1. **主程序重启**：word_pool/feedback 改动需 v3-backend 重启生效（用户确认 unit 名）
2. **R-11 replied 回写**：B3 --process 后原 sent 转 replied——D2 回复率数据开始积累
   ——观察 1-2 天确认 B4 不误释放（R-14 同步修正判定）
3. **R-15 社媒-only**：已订阅的社媒-only cold（存量）需人工/B4 滚动清理——本次只防新订阅
4. **R-20 url_source 标记**：~~下游两源校验未接线（待续项）~~ ✅ **已修**（2026-09-03
   ——6be114b email_screen_cases `_identity_check`：http_verify 源官网首页须含
   tagline 身份特征——同名他司/目录站拦截 + decisions 留痕——人工源豁免）
5. **R-13 同地址去重**：若历史有合法重复触达需求（极少数）会被拦——敲门砖一地址一封
   语义符合设计
6. **2.7 builder processed 谓词**：~~待续（需协调 B3/builder 两模块）~~ ✅ **已修**
   （2026-09-03——7e34125 去 processed 依赖：builder 独立消费回复流 90 天窗 +
   is_bounce 排除 + objection_kb.source_id 幂等——含 B3 补料行防重）
