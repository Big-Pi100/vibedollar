# 推广数据底座竞品识别方案（2026-08-30——案例库标记为主·最终版）

> 问题: 推广数据底座（案例库/订阅池/选材链路）的竞品识别全靠人工
> 黑名单——刚被深度竞品分析证明会误判（5 个误判: Zyncli 实为插图
> 生成器/Nektr 实为建站/RankedByAI 域名已死/Scalestack 实为企业数据层/
> Voris 实为 AI 归因——全因"按候选帖主题推断"）
> 目标: 竞品识别系统化——案例库打标签 + 代码层强校验（不靠"人记得查文档"）
> 依据: docs/marketing/competitor-analysis-vibedollar-20260830.md
>       （深度分析——真同类清单已确认）
> 方案沿革: 初版（案例库字段）→ Review 误判（改独立清单——过度设计）
>   → 用户纠正（案例库标记即可——核实选材入口全从案例库出发——成立）

---

## 〇、为什么"案例库标记"足够（用户纠正——核实成立）

```
关键事实（2026-08-30 核实）: 所有营销选材入口都从案例库出发:
  - merge_case_to_sub（案例→订阅）: 输入 = 案例库案例
  - email_screen_cases（候选→邮箱→订阅）: TARGETS 硬编码 + _case_url
    查案例库
  - 垂直文/敲门砖选材: 案例库/订阅池（订阅池由案例库建）

推论: 竞品要进入选材 → 必须先"在案例库"（作为候选案例）
  → 在案例库打 is_competitor 标签 → 所有选材入口天然拦截
  → 不在案例库的竞品（如 F5Bot）根本不会进入选材流程（无案例不会被
    选中）——不需要独立清单去覆盖它们
✅ 结论: 案例库 is_competitor 标签 = 全部所需——无需第二份数据源
❌ 之前的"独立竞品清单"是过度设计（把校验源与选材输入源割裂——
   实际选材从案例库挑, 非"任意产品来订阅"）
```

---

## 一、现状核实（2026-08-30 实证）

```
❌ 案例库（486 案例）无竞品标记字段（knowledge/cases/*.yaml 无
   is_competitor——gummysearch.yaml 实测无此字段）
❌ merge_case_to_sub.py 无黑名单校验（订阅前不查竞品——靠"人记得查
   文档"——Zyncli 事故同源）
❌ 黑名单是人工文档（competitor-blacklist——刚证明人工会误判 5 个）
✅ 有: comp_01 竞品监控账号（人工订阅 9 个——竞争情报——但也是
   人工清单）
```

## 二、真同类清单（深度分析确认——打标签判定依据）

```
直接竞品（Reddit lead gen/监控/线索——与 vibedollar 同赛道）:
  LeadSleuth / F5Bot / Syften / GummySearch(已死) / RedLeads(redleads.app)
  / reddapi.dev / Linkeddit + 长尾（RedReach/SignalPipe/LeadSniper/
  RedToLead/LeadsFromURL/Buska）
GEO 延伸竞品（vibedollar 官网 SEO/GEO 优化对手）:
  Peec AI / Profound / Otterly.ai + HubSpot AEO Grader/Semrush AI Toolkit
非竞品（深度分析移出——曾误判——标 false 防再误判）:
  Zyncli(插图)/Nektr(建站)/RankedByAI(域名死)/Scalestack(企业数据层)/
  Voris(AI归因)
```

## 三、修复方案（案例库标记为主——3 步）

### ① 案例库打 is_competitor 标签（数据层——核心）

```yaml
# knowledge/cases/{id}.yaml 新增:
is_competitor: true        # true=竞品（选材排除）; false/缺失=非竞品
competitor_type: direct    # direct(Reddit lead gen) / geo(延伸)
competitor_verified: '2026-08-30'   # 核实日期（深度分析确认）
```

- **回填**（scripts/backfill_competitor.py）:
  - 按真同类清单匹配案例库 id/name → 在库的标 true（GummySearch 等）
  - 误判的（Scalestack 等在库的）→ 标 false（防再误判）
  - **不在库的竞品不需要造案例**（它们不会进入选材——见 §〇）
  - 幂等（已有标记不覆盖）
- **覆盖范围说明**: 只标记"案例库中存在的竞品/误判"——在库的标上
  即全部所需（选材入口全从案例库出发）

### ② 选材链路代码层强校验（强制——不靠人记）

```
订阅前（merge_case_to_sub）: 查案例 is_competitor → true → 拒绝并提示
  "竞品（案例库标记——核实日期）——不建订阅"
候选筛选（email_screen_cases）: 输出过滤 is_competitor=true
垂直文主角 / 敲门砖对象: 排除 is_competitor=true
入口区分（关键）:
  ✅ merge_case_to_sub（营销订阅入口——outreach/seo 轨）→ 拒绝竞品
  ✅ comp_01 竞品监控入口（hot_content 轨）→ 不受限（订阅竞品是
     故意的——竞争情报）——两个入口分开校验
```

### ③ 新案例入库疑似竞品提示（补丁式——防未来漏标）

```
信息源插件入库时:
  规则判定: description（官网/案例库描述——产品定位——非候选帖主题）
  含 Reddit+lead gen/监控/线索/alternative 语义 → 提示"疑似竞品——
  请人工确认"（写入待确认队列, 不自动标）
  确认后: 标 is_competitor（校验生效）
宁缺毋错: 不确定留空人工复核——不误伤非竞品
```

## 四、验收

| 项 | 标准 |
|---|---|
| ① 标签 | 案例库中存在的竞品/误判全部标记（在库覆盖——GummySearch=true 等）|
| ② 强校验 | merge_case_to_sub 对 is_competitor=true 案例返回拒绝; email_screen/垂直文/敲门砖过滤——营销入口生效、comp_01 监控入口不受限 |
| ③ 自动提示 | 新入库疑似竞品进待确认队列（不自动标——宁缺毋错）|

## 四b、细化实施步骤（可执行）

### 步骤 1: backfill_competitor.py（打标签——范围已核实）

```
范围（2026-08-30 实测——深度分析 21 个竞品/误判中, 案例库只在库 2 个）:
  ✅ gummysearch.yaml → is_competitor: true, competitor_type: direct
  ✅ scalestack.yaml → is_competitor: false（误判——防再误判）
  （其余 19 个不在案例库——不造案例——见 §〇: 不在库=不参与选材）

实现:
  scripts/backfill_competitor.py:
    MARKS = {
      "gummysearch": {"is_competitor": True, "competitor_type": "direct"},
      "scalestack":  {"is_competitor": False, "competitor_type": ""},
    }
    对 knowledge/cases/{id}.yaml: 存在 → 写字段（幂等——已有 is_competitor
    不覆盖）+ enrichment.fields.is_competitor.status=manual_verified
    不存在 → skip（不造案例）
  运行: python scripts/backfill_competitor.py
  验收: gummysearch.yaml/scalestack.yaml 含 is_competitor 字段
```

### 步骤 2: merge_case_to_sub 校验（订阅前拦截）

```
插入点: merge_case_to_sub.py L78 `for product in products:` 循环内,
  vibe_subscribe 调用前:
  def _is_competitor(product: str) -> str:
      """产品名 → 案例库 → is_competitor? 返回类型或 ''。"""
      slug = product 规范化（小写去空格→连字符/下划线）
      f = knowledge/cases/{slug}.yaml
      存在 → 读 is_competitor / competitor_type
      不存在 → ''（非竞品——不拦截）
  # 循环内:
  comp = _is_competitor(product)
  if comp:
      print(f"[BLOCKED] 竞品 {product} (type={comp})——不建订阅")
      continue   # 跳过——不调 vibe_subscribe
  # 否则正常订阅流程
入口区分: 本脚本 = 营销订阅入口——校验生效;
  comp_01 竞品监控订阅不走本脚本（另一入口）——不受影响
验收: 传 gummysearch 参数 → 输出 [BLOCKED]; 传非竞品 → 正常
```

### 步骤 3: email_screen_cases 过滤（候选筛选）

```
email_screen_cases.py: 结果输出前, 对每个 name 调 _case_url(name) 拿到
  slug → 读 is_competitor → true 则标记"竞品——跳过"（不输出为候选）
  （email_screen 的 TARGETS 含 Nektr/Voris 等——其中 Nektr/Voris 虽非
    竞品（深度分析移出）但若案例库标 false 不拦截——正常）
验收: TARGETS 里加 gummysearch → 输出"竞品跳过"
```

### 步骤 4: 垂直文/敲门砖选材排除（含人工确认）

```
垂直文主角选择: 选材逻辑前过滤 is_competitor=true 案例
  （现状: 垂直文选材在素材管线/人工判断——加"查案例库标签"步骤）
敲门砖对象: outreach 选收件人时过滤 is_competitor=true
  （W3 起——v4.4 模板复用——排除竞品）
验收: 选材清单不含 gummysearch
```

### 步骤 5: 新入库疑似竞品提示（补丁）

```
信息源插件（starterstory/whatlaunched 等）入库 apply_to_case 时:
  规则（description 含: reddit + (lead gen|monitor|intent|线索|
    alternative) 或 name 含 known competitor 词）→ 写
  enrichment.fields.is_competitor.suspected=true（待确认——不自动标）
  + 打印"疑似竞品: {name}——请人工确认后标 is_competitor"
  人工确认: 编辑 yaml 标 is_competitor true/false
验收: 入库含"reddit lead generation"描述的案例 → suspected 提示
```

### 步骤 6: 回归验证

```
① 订阅 gummysearch → BLOCKED（merge 校验生效）
② email_screen 跑 TARGETS → gummysearch 跳过
③ 垂直文/敲门砖选材 → 不含竞品
④ comp_01 竞品监控订阅 gummysearch → 不受限（另一入口）
⑤ 误判防复发: scalestack 案例标 false——若未来又被选材 → 放行
   （但深度分析已确认非竞品——正确）
```

## 五、红线保持

```
✅ 竞品监控（comp_01）不变——竞品识别 ≠ 不监控: 监控竞品情报仍进行
   （标签只影响营销选材排除——不建订阅/不发邮件/不当垂直文主角）
✅ 入口区分: 校验只作用于营销订阅入口——comp_01 监控订阅入口不受限
✅ 宁缺毋错: 自动判定不确定留空（人工复核）——不误伤非竞品
✅ 判断依据 = 官网/案例库描述（产品定位）——非候选帖主题
   （深度分析教训——Zyncli 误判根因）
```

## 六、与黑名单文档的关系

```
competitor-blacklist-20260827.md（人工文档）→ 保留作"决策记录 + 人工
  复核入口"; 数据底座校验以案例库 is_competitor 字段为准（代码读字段
  非读文档）——两者同步: 黑名单更新时同步打标签
```

## 七、方案沿革记录（Review 修正过程）

```
v1（初版）: 案例库 is_competitor 字段为主 —— 方向正确
v2（Review 误判）: 改成独立竞品清单（data/competitors.json）——
  理由"案例库覆盖率仅 2/21 校验兜不住"
  ❌ 错误: 把校验源与选材输入源割裂——实际选材全从案例库出发,
     不在库的竞品根本不会进入选材——独立清单是过度设计
v3（最终——用户纠正）: 回到案例库标记为主——核实选材入口全从
  案例库出发（merge_case_to_sub/email_screen 均查案例库）——
  案例库 is_competitor = 全部所需
📌 教训: 方案设计先核实"数据从哪来、选材从哪出发"——不预设
   数据缺口（覆盖率 2/21 不是缺口——不在库=不参与选材=无需覆盖）
```
