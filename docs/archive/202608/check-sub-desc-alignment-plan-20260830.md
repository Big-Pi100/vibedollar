# check_sub_desc_alignment.py 方案（订阅描述一致性校验——2026-08-30）

> 目的: 订阅描述 vs 案例库/官网描述——LLM 语义一致性校验——机制拦截
> （Kommodo 案例: 订阅=Deck(推断) vs 案例库=录屏(实证)——人工 review 才发现——
> 本脚本让"数据对齐"自动化——不再靠人工）
> 决策: 调用 LLM 对比（用户定调——语义一致性判断是 LLM 强项——不自研规则）

---

## 一、功能（做什么）

```
遍历营销账号 active 订阅 → 每订阅 product vs 对应案例库 description
→ LLM 判断语义是否指同一产品/同一件事
→ 输出: 一致 / 冲突（告警）/ 无案例（无法校验）/ 存疑
```

## 二、输入/输出

### 输入
```
① 订阅列表: vibe_list_subs（公网 MCP——遍历 mkt_01~10——active）
   - subscription_id / product（订阅描述）
② 案例库: knowledge/cases/*.yaml（本地）
   - 按产品名 slug 匹配（Kommodo → kommodo.yaml）
   - description（信息源实证——Starter Story 等）
   - url（官网——备查）
③ LLM: DEEPSEEK_API_KEY（复用——与 material/run.py 同源）
```

### 输出
```
对齐报告（stdout + 可选落盘 docs/reports/）:
  一致   N 个  —— 订阅描述与案例库一致（正常）
  冲突   M 个  —— 订阅描述与案例库语义不符（告警——需人工修正）
  无案例 K 个  —— 案例库无此产品（无法校验——标注——规则③: 官网未确认）
  存疑   X 个  —— LLM 不确定（人工复核）
冲突清单: 每行 [sub_id] 订阅描述(截断) vs 案例库描述(截断) —— 差异点
```

## 三、核心逻辑（LLM 对比）

### 匹配
```
订阅 product → 产品名（取 product 首词/名称）→ slug → 案例库 yaml
（同 merge_case_to_sub / email_screen 的 _case_url 匹配逻辑——复用）
无案例 → 无法校验（标注——非冲突——可能新品未入库）
```

### LLM Prompt（一致性判断）
```
输入:
  A = 订阅描述（product 字段——完整）
  B = 案例库 description（信息源实证）
任务: 判断 A 和 B 是否描述【同一个产品的同一件事/定位】?
输出 JSON: {"verdict": "consistent|conflict|uncertain",
            "reason": "一句话理由"}
规则:
  - 指同一产品 + 定位一致 → consistent
  - 同一产品但定位明显不同（录屏 vs 演示文稿）→ conflict
  - 信息不足/边界 → uncertain（不武断——宁缺毋错）
```

### 关键设计点
```
① 判定严格度: 只对"明显冲突"告警（录屏 vs PPT）——
   同义近义（"screen recorder" vs "recording app"）→ consistent
   ——LLM 天然处理，不需要规则
② 冲突才拦: 一致/存疑不动作——冲突输出告警（人工修正订阅描述）
③ 幂等: 只读（list + 本地 yaml + LLM）——不改任何数据——
   安全（对齐 = 校验，发现冲突后由人工/脚本修）
④ 成本: 每订阅 1 次 LLM 调用（10 账号 × 每账号订阅数——
   营销订阅 ~10 个 → ~10 次/跑——低频（手动跑/巡检时）——成本可控
⑤ 复用: call_llm（word_initializer 同源）——不新造 LLM 调用
```

## 四、命令行

```
python scripts/check_sub_desc_alignment.py            # 全量校验（mkt_01~10）
python scripts/check_sub_desc_alignment.py --key mkt_08  # 单账号
python scripts/check_sub_desc_alignment.py --dry-run    # 只打印不落盘
```

## 五、与官网确认规则的关系（§三②落地）

```
官网确认规则 §三②: "订阅描述 vs 案例库 description 语义差大 → 拒绝/告警"
→ 本脚本 = 该条的自动化实现（巡检式——跑一次出冲突清单）
→ 配套 fix 脚本（人工确认后修订阅描述——如 Kommodo 293 已修）
→ 未来可接 CI/巡检（cron 每日跑——冲突即告警）
```

## 六、验收

| 项 | 标准 |
|---|---|
| 遍历 | mkt_01~10 active 订阅全部列出 |
| 匹配 | 订阅 → 案例库 slug 匹配正确（Kommodo → kommodo.yaml）|
| LLM 判定 | 一致/冲突/存疑 三态输出 + reason |
| 冲突检出 | Kommodo 类（录屏 vs Deck）→ 标 conflict（复现验证）|
| 安全 | 只读不改数据——幂等 |
| 报告 | 一致/冲突/无案例/存疑 统计 + 冲突清单 |

## 七、边界与风险

```
✅ 只读安全（不改订阅/案例库——LLM 只读判断）
✅ 判定不武断: 冲突才告警——存疑人工复核（宁缺勿错——对齐规则同源）
⚠️ LLM 误判可能（边界产品）——存疑态兜底——人工复核
⚠️ 无案例的订阅无法校验——标注（非冲突）——官网确认规则③ 覆盖
📌 定位: 巡检工具（跑一次看对齐状态）——非阻塞服务（不拦订阅——
   只告警——修不修由流程决定）
```

---

*方案——待确认后实施（复用 call_llm + _case_url 匹配——改动小）*
