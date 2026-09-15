# 信号词库 LLM 蒸馏自迭代方案（v1.0）

> 状态：方案待审（未实施）
> 日期：2026-08-15
> 作者：SoftwareCompany Expert
> 关联：`tools/llm_cross_eval.py`（已建）、`pipeline/signal_lexicon.py`（待改）

---

## 1. 背景与动机

### 1.1 现状
`vibe_reddit` 的帖子相关性（`intent`）与评论相关度（`relevance`）由 `signal_lexicon.py`
的 6 类信号词库（pain_point / solution_request / alternatives / money / optimization /
advice_request）以纯正则规则打分（零 LLM）。

### 1.2 问题（LLM 交叉评估实证）
`tools/llm_cross_eval.py` 用真实链路（product → M3 扩展 → 联网搜索）采样 66 条
帖子+评论，让 LLM 独立判断（relevant + is_signal），与公式打分对比：

| 维度 | 一致 | 漏判（公式弱）| 误报（公式强）| 相关系数 |
|------|------|------------|------------|---------|
| 相关性 relevant | 56% | 33% | 11% | 0.02 |
| 需求信号 is_signal | 47% | 23% | 30% | 0.02 |

**相关系数 ≈ 0**：公式与 LLM 判断基本无关联，存在系统性偏差。

### 1.3 三个结构性缺陷
1. **缺句式 pattern（漏判主因）**：真实买家说法未覆盖
   - `"How are you keeping track of clients?"` → 公式 15 分，LLM 90 分
   - `"I use folk, you can also use Google Sheets"`（对比工具）→ 公式 1 分，LLM 85 分
   - `"How much invoice data are you entering manually?"` → 公式 0 分，LLM 80 分
2. **泛句式过权（误报主因）**：`"how do you deal"`、`"advice for"` 等通用求建议句式
   被当强信号（yoga 定价帖公式 100 分，LLM 10 分）
3. **无角色区分**：不区分买家 / 卖家（`I built a Mac app...` 是卖家却打 60 分）/ 求职者

---

## 2. 目标

通过 **LLM 蒸馏**（LLM 当裁判，公式当选手）把公式与 LLM 的一致率提升到 **≥95%**，
且通过 **双词库并行 + 影子验证 + 原子替换** 保证线上零风险。

---

## 3. 总体架构（双词库交替 = 蓝绿部署）

```
                    ┌────────────────────────────────┐
  正式词库 (prod)    │   迭代副本 (candidate) 测试集达标    │
  ──────────────     └───────────────┬────────────────┘
        ▲                            ↓
        │                    影子运行（线上并行打分，不生效）
        │                    ┌────────────────────────┐
        │                    │ 稳定期：无异常 + 差异合理     │
        │                    └───────────┬────────────┘
        │                                ↓
        └────────── 原子替换 ←───────────┘ (prod = candidate)
                          ↓
              新一轮：新 candidate 基于新 prod 快照继续迭代
```

### 3.1 词库文件化
```
pipeline/signal_lexicon.py  （逻辑不变，改为从文件加载）
  → data/lexicon_prod.json         （正式词库）
  → data/lexicon_candidate.json    （迭代副本）
运行时加载：环境变量 ACTIVE_LEXICON=prod|candidate
```

### 3.2 影子模式（关键安全阀）
```
线上 vibe_reddit 响应照常用 prod 词库打分
同时用 candidate 词库跑一遍 match_signals（纯正则，毫秒级，零 LLM）
只记录差异到 shadow_log：{url, prod_score, cand_score, 差异分类}
不改响应 → 用户无感知
```

### 3.3 替换条件（影子稳定期）
```
candidate 在影子模式跑 N 次调用（默认 500 次）
检查：
  - 无异常
  - 信号命中率变化 ≤ ±15%
  - 漏判（prod 有、cand 无）< 阈值
→ 满足 → 原子切换（改 ACTIVE_LEXICON + 重启）→ 新 candidate 备份 prod
```

---

## 4. 离线自迭代脚本（tools/auto_iterate.py）

### 4.1 流程
```
前置：固定测试集 test_set.json（LLM ground truth 固化，含 100-200 条真实样本）
 ① 用当前词库跑公式评估（vs 固定 ground truth）
 ② 一致率 ≥95%？ ─是→ 毕业，输出报告，退出
        │否
 ③ 取漏判/误报样本 → 调 LLM 分析：
     漏判样本 → 建议新增 pattern（如 "keeping track"）
     误报样本 → 建议删除/降权 pattern（"how do you deal"）
 ④ LLM 输出 JSON 补丁 → 脚本校验（正则可编译 + 白名单词性）
 ⑤ 应用到词库副本 → 重跑评估
 ⑥ 一致率提升？ ─是→ 应用正式词库（git 提交点）→ 回到 ①
        │否
      回滚副本 → 换下一批补丁 → 再试（最多 K 轮）
 ⑦ K 轮无提升 → 停，输出"卡在哪"报告
```

### 4.2 LLM 补丁 prompt（核心）
```
输入：漏判样本文本 + LLM 判定理由
任务：提炼 1-3 个正则 pattern，要求：
  - 精确匹配买家句式（如 \bkeep(ing)? track of\b）
  - 不匹配闲聊（用 \b 词边界）
输出 JSON：{"add": ["pattern..."], "remove": ["category:pattern"]}
```

### 4.3 安全机制
| 风险 | 措施 |
|------|------|
| 补丁语法错误 | 应用前 `re.compile` 校验 + pattern 白名单 |
| 补丁反而降分 | 先副本评估，提升才合并，否则自动回滚 |
| 死循环 | 每轮最多 K 个补丁 + N 轮无提升强制停 |
| 词库面目全非 | 加/删 pattern + 权重调整均需副本评估验证；单轮补丁数/权重幅度受限 |

### 4.4 迭代节奏（VPS 后台跑）
```
1 轮 ≈ 评估（公式快）+ LLM 补丁分析（60-90s）+ 副本验证（快）
一轮约 3-5 分钟 → 20 轮内见结果（≤2 小时）
日志实时写 /tmp/auto_iterate.log
```

---

## 5. 实施计划（分阶段，离线先行）

| 阶段 | 内容 | 是否动生产 | 前置 |
|------|------|-----------|------|
| **P1（当前）** | 建固定测试集 + 离线自迭代脚本 | 否 | 已完成评估工具 |
| **P2** | candidate 在测试集迭代到 ≥95% | 否（改副本）| P1 |
| **P3** | 运行时改造方案评审（文件化 + 影子模式）| 是（需审批）| P2 达标 |
| **P4** | 影子验证 → 原子替换 | 是（需审批）| P3 通过 |
| **P5** | 新一轮迭代（candidate 基于新 prod）| 循环 | P4 |

> 铁律：P3/P4 涉及运行时，必须先出详细改造方案并获用户批准。

---

## 6. 风险与回滚

### 6.1 风险
- **LLM 补丁质量不稳**：补丁一律过副本评估，降分即弃
- **测试集过拟合**：固定测试集可能不代表全量分布 → 影子阶段用线上真实流量再验证
- **词库膨胀**：只加 pattern 会让词库越来越大 → 定期"误报驱动"的清理轮
- **影子模式开销**：双词库并行打分是纯正则毫秒级，可忽略

### 6.2 回滚
- 词库文件化后，每次替换前备份 `lexicon_prod.json.bak`
- 影子阶段发现问题 → 不切换即可
- 切换后发现异常 → 恢复 `.bak` + 重启（秒级）

---

## 7. 保密红线（必须遵守）

- `data/lexicon_prod.json` / `lexicon_candidate.json` **加入 .gitignore**（防进公开仓库）
- 自迭代脚本、补丁 prompt、测试集 **不包含** 词库内容本身
- LLM 调用输入只含：产品词 + 帖子/评论文本（公开 Reddit 数据），不含词表/权重/方法论
- 本方案文档内部存档，不公开

---

## 8. 已确认事项（2026-08-15 用户拍板）

- [x] Q1：影子期标准 = **500 次调用 + 信号命中率变化 ≤ ±15% + 无异常**
- [x] Q2：词库修改范围 = **加/删 pattern + 权重均可修改**（补丁经副本评估验证，降分即弃）
- [x] Q3：仓库公私属性 =
  - **vibedollar 仓库 = 私有** → `data/lexicon_*.json` 可上传（但仍建议 .gitignore 防误推）
  - **vibedollar-skill 仓库 = 公开** → 任何词库内容/方法论细节严禁进入，发布前严格保密审查
- [x] Q4：毕业后 LLM 抽检模式 = **单独做**（不并入自迭代脚本）
