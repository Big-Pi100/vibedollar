# Product Hunt → MCP 找客户测试报告

**日期**: 2026-08-17
**服务**: vibedollar v2（生产，mcp.vibedollar.net）
**测试账号**: free tier / demo 配额（max_results=3）
**数据源**: Product Hunt 真实项目（2026-08-17 发布，Atom feed + WebFetch 抓取）

---

## 测试方法

1. 从 Product Hunt Atom feed 抓取真实项目（50 个）→ 选 6 个有明确目标用户的
2. 用产品描述作为输入，调 `vibe_reddit` 找潜在客户
3. 记录：线索数 / 相关性分数 / 来源 subreddit / 耗时

## 测试项目与结果

| # | Product Hunt 项目 | 目标用户 | 线索数 | 均分 | 耗时 |
|---|---|---|---|---|---|
| 1 | **CostLogic**（AI 建筑成本估算）| 承包商/预算员 | 3 | **95** | 158s |
| 2 | **Vidaya**（健康评分 App）| 量化自我人群 | 3 | **88** | 157s |
| 3 | **Expeditione**（3D 交互百科）| 学生/教育者 | 3 | **82** | 222s |
| 4 | **Chert**（FaceTime AI 代理）| iOS 开发者 | 3 | **40** | 193s |
| 5 | **Inferock Bench**（LLM API 审计）| AI/ML 工程师 | 3 | **88** | 133s |
| 6 | **AirAlarm**（睡眠唤醒闹钟）| 睡眠质量问题人群 | 3 | **91** | 152s |

**总计: 6/6 项目成功, 18 条线索**

---

## 线索明细（按项目）

### 1. CostLogic — AI construction takeoff and cost estimation software
- `[95]` r/estimators: "what construction estimating software do you prefer?" ← **直接求推荐**
- `[95]` r/estimators: "Underground utility estimating spreadsheet recommendations" ← **换工具信号**
- `[95]` r/estimators: "concrete estimators - what are you using?" ← **工具选择中**

### 2. Vidaya — healthspan score from wearables, labs and DNA
- `[95]` r/QuantifiedSelf: "Does Oura hate people who want to do QS?" ← **现有方案不满**
- `[85]` "Looking for an app to bring all my health data together" ← **直接求方案**
- `[85]` "Do y'all actually understand your blood test results?" ← **痛点抱怨**

### 3. Expeditione — interactive 3D encyclopedia
- `[90]` "built a platform where users can interact with 3D models" ← **同类创作者**
- `[85]` "What do you do when the textbook diagrams are hard for students" ← **教育痛点**
- `[70]` "I created a 3d solar system..." ← **同类创作者**

### 4. Chert — AI video agents over FaceTime (iOS dev)
- `[70]` "Now that we can actually FaceTime our AI companions..." ← **需求讨论**
- `[30]` expo-callkit-telecom: modern CallKit + Core-Telecom integration ← **相关技术栈**
- `[20]` AI Agent for iOS ← **泛相关**
*(较新领域，Reddit 信号稀疏，分数偏低属合理)*

### 5. Inferock Bench — receipt for every LLM API call
- `[95]` "How to Track API Usage if sending Requests via URL not Client" ← **直接痛点**
- `[90]` "AI agents are eating my API budget alive. How are you guys..." ← **成本痛点**
- `[80]` r/ClaudeAI: "Billing is Mysterious" ← **对账单不满**

### 6. AirAlarm — wake at end of sleep cycle
- `[92]` r/sleepcycle: "alarm not sounding :(" ← **现有闹钟失败**
- `[90]` "Do any of you guys actually wake up feeling refreshed?" ← **求方案**
- `[90]` "I have an idea for a wearable alarm clock that forces you to..." ← **同思路用户**

---

## 结论

1. **服务有效**：6/6 真实 Product Hunt 项目都找到潜在客户，全部带相关性评分和理由
2. **线索质量高**：18 条中 11 条评分 ≥85，多数是直接求推荐/换工具/痛点抱怨（高商业意图）
3. **领域普适**：建筑（B2B）/健康（消费）/教育（内容）/AI 开发（开发者工具）/睡眠（消费）全覆盖
4. **新颖领域信号稀疏**：Chert（FaceTime AI 代理，极新品类）分数偏低——Reddit 上还没多少人讨论，符合预期
5. **耗时**：单次 130-220s（实时模式），可接受

**验证结论：vibedollar 能基于 Product Hunt 真实项目的产品描述，找到正在寻找该解决方案的潜在客户。**
