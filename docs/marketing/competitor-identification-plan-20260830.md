# 推广数据底座竞品识别方案（2026-08-30）

> 问题: 推广数据底座（案例库/订阅池/选材链路）的竞品识别全靠人工
> 黑名单——刚被深度竞品分析证明会误判（5 个误判: Zyncli 实为插图
> 生成器/Nektr 实为建站/RankedByAI 域名已死/Scalestack 实为企业数据层/
> Voris 实为 AI 归因——全因"按候选帖主题推断"）
> 目标: 竞品识别系统化——自动判定 + 代码层强校验（不靠"人记得查文档"）
> 依据: docs/marketing/competitor-analysis-vibedollar-20260830.md
>       （深度分析——真同类清单已确认）

---

## 一、现状核实（2026-08-30 实证——修正版）

```
❌ 案例库（486 案例）无竞品标记字段（knowledge/cases/*.yaml 无
   is_competitor 字段——gummysearch.yaml 实测无此字段, 仅 id/name/
   status/tagline/description/url 等）
❌ merge_case_to_sub.py 无黑名单校验（订阅前不查竞品——靠"人记得查
   文档"——Zyncli 事故同源）
❌ 黑名单是人工文档（competitor-blacklist——刚证明人工会误判 5 个）
🔴 关键事实（Review 修正）: 竞品在案例库覆盖率极低——
   实测 21 个目标竞品/误判中, 案例库只有 gummysearch + scalestack
   （2/21）——其余 19 个（LeadSleuth/F5Bot/Syften/RedLeads/reddapi/
   Linkeddit/Peec/Profound/Otterly/Zyncli/Nektr/RankedByAI/Voris/
   长尾 6 个）都不在库
   → 原因: 案例库是"已被选材的案例"——竞品常被选材流程天然排除
     ——竞品在库率天然低
   → 影响: 靠"案例库 is_competitor 字段"做校验——竞品大多不在库 →
     查不到 → 视为非竞品放行——正是要防的误判（校验兜不住）
✅ 有: comp_01 竞品监控账号（人工订阅 9 个——竞争情报——但也是
   人工清单）
```

## 二、真同类清单（深度分析确认——回填判定依据）

```
直接竞品（Reddit lead gen/监控/线索——与 vibedollar 同赛道）:
  LeadSleuth / F5Bot / Syften / GummySearch(已死) / RedLeads(redleads.app)
  / reddapi.dev / Linkeddit + 长尾（RedReach/SignalPipe/LeadSniper/
  RedToLead/LeadsFromURL/Buska）
GEO 延伸竞品（vibedollar 官网 SEO/GEO 优化对手）:
  Peec AI / Profound / Otterly.ai + HubSpot AEO Grader/Semrush AI Toolkit
非竞品（深度分析移出——曾误判）:
  Zyncli(插图)/Nektr(建站)/RankedByAI(域名死)/Scalestack(企业数据层)/
  Voris(AI归因)
```

## 三、修复方案（3 层——Review 修正: 核心校验层 = 独立竞品清单）

### ① 独立竞品清单（核心校验数据源——新增）

```json
// data/competitors.json（机器可读——覆盖全量 21+ 竞品——不依赖案例库）
[
  {"name": "LeadSleuth", "url": "leads.zalize.com",
   "type": "direct", "verified": "2026-08-30"},
  {"name": "F5Bot", "url": "f5bot.com", "type": "direct", "verified": "2026-08-30"},
  ...
  {"name": "Peec AI", "url": "peec.ai", "type": "geo", "verified": "2026-08-30"},
  ...
]
```

- **依据**: 深度分析确认的真同类清单（12 direct + 4 geo）+ 长尾 6 +
  误判 5（标 false——防未来再误判）
- **为什么独立清单**: 案例库覆盖率 2/21（竞品天然不在库）——
  校验数据源必须独立覆盖全量, 不能靠案例库字段
- **全量覆盖**: 直接竞品 12 + GEO 4 + 长尾 6 + 误判 5 = 27 条

### ② merge_case_to_sub 代码层强校验（强制——查清单不查案例库）

```
订阅前: 查 data/competitors.json（按名称/域名匹配）→
  type=direct|geo → 拒绝并提示"竞品（清单核实 2026-08-30）"
  （不再靠"人记得查黑名单文档"——代码强制 + 覆盖全量）
入口区分（关键）:
  ✅ merge_case_to_sub（营销订阅入口——outreach/seo 轨）→ 拒绝竞品
  ✅ comp_01 竞品监控入口（hot_content 轨）→ 不受限（订阅竞品是
     故意的——竞争情报）——两个入口分开校验
选材链路同步:
  - 邮件收件人选择（email_screen_cases）: 输出过滤竞品清单
  - 垂直文主角（SEO 选材）: 排除竞品（LeadSleuth 事故教训）
  - 敲门砖对象: 排除竞品
```

### ③ 案例库 is_competitor 标记（次要层——数据完整性）

```yaml
# knowledge/cases/{id}.yaml 新增（仅对在库的竞品/误判标——2/21 覆盖）:
is_competitor: true        # true=竞品（选材排除）
competitor_type: direct    # direct / geo
competitor_verified: '2026-08-30'
```

- **回填**: 在库的 gummysearch=true / scalestack=false（其余不在库——
  不强制造案例——独立清单已覆盖）
- **作用**: 数据完整性 + 案例库内查询可用（非校验主力）

### ④ 新竞品自动判定（补丁式——防未来新增漏标）

```
信息源插件入库时:
  规则判定: description 含 Reddit+lead gen/监控/线索/alternative 语义
  → 提示"疑似竞品——请人工确认"（写入待确认队列, 不自动标）
  确认后: 加入 data/competitors.json（校验生效）+ 案例库标记
📌 判定依据 = 官网/案例库描述（产品定位）——非候选帖主题
  （深度分析教训——Zyncli 误判根因）
宁缺毋错: 不确定留空人工复核——不误伤非竞品
```

## 四、验收

| 项 | 标准 |
|---|---|
| ① 独立清单 | data/competitors.json 覆盖 27 条（12 direct+4 geo+6 长尾+5 误判）|
| ② 强校验 | merge_case_to_sub 对清单内竞品返回拒绝（不建订阅）——营销入口生效、comp_01 监控入口不受限 |
| ③ 案例库标记 | 在库的 gummysearch=true / scalestack=false（数据完整性）|
| ④ 自动判定 | 新入库疑似竞品进待确认队列（不自动标——宁缺毋错）|
| ⑤ 选材链路 | email_screen/垂直文/敲门砖均排除清单内竞品 |

## 五、红线保持

```
✅ 竞品监控（comp_01）不变——竞品识别 ≠ 不监控: 监控竞品情报仍进行
   （自动标记只影响营销选材排除——不建订阅/不发邮件/不当垂直文主角）
✅ 入口区分: 校验只作用于营销订阅入口——comp_01 监控订阅入口不受限
   （两个入口分开校验——方案 §三② 已写明）
✅ 宁缺毋错: 自动判定不确定留空（人工复核）——不误伤非竞品
✅ 判断依据 = 官网/案例库描述（产品定位）——非候选帖主题
   （深度分析教训——Zyncli 误判根因）
```

## 六、与黑名单文档的关系

```
competitor-blacklist-20260827.md（人工文档）→ 保留作"决策记录 + 人工
  复核入口"; 数据底座校验以 data/competitors.json 为准（代码读清单
  非读文档）——两者同步: 黑名单更新时同步更新清单
```

## 七、Review 修正记录（2026-08-30）

```
❌ 原方案假设: 竞品在案例库（靠 is_competitor 字段校验）
✅ Review 修正: 实测案例库覆盖率仅 2/21——竞品天然不在库（选材
   流程排除）——校验数据源改为独立竞品清单（覆盖全量 27 条）——
   案例库字段降为次要（数据完整性）
❌ 原方案 §一 表述: "gummysearch.yaml 含 competitor: False"——实测
   是无此字段（非 False 值）——已修正
✅ 新增: 入口区分（营销订阅 vs comp_01 监控）——校验作用域明确
```
