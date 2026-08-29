# 推广数据底座竞品识别方案（2026-08-30）

> 问题: 推广数据底座（案例库/订阅池/选材链路）的竞品识别全靠人工
> 黑名单——刚被深度竞品分析证明会误判（5 个误判: Zyncli 实为插图
> 生成器/Nektr 实为建站/RankedByAI 域名已死/Scalestack 实为企业数据层/
> Voris 实为 AI 归因——全因"按候选帖主题推断"）
> 目标: 竞品识别系统化——自动判定 + 代码层强校验（不靠"人记得查文档"）
> 依据: docs/marketing/competitor-analysis-vibedollar-20260830.md
>       （深度分析——真同类清单已确认）

---

## 一、现状核实（2026-08-30 实证）

```
❌ 案例库（486 案例）无竞品标记字段（knowledge/cases/*.yaml 无
   is_competitor——gummysearch.yaml 实测含 competitor: False）
❌ merge_case_to_sub.py 无黑名单校验（订阅前不查竞品——靠"人记得查
   文档"——Zyncli 事故同源）
❌ 黑名单是人工文档（competitor-blacklist——刚证明人工会误判 5 个）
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

## 三、修复方案（3 层）

### ① 案例库加 is_competitor 标记（数据层）

```yaml
# knowledge/cases/{id}.yaml 新增字段:
is_competitor: true        # true=竞品（订阅/选材排除）; false/缺失=非竞品
competitor_type: direct    # direct(Reddit lead gen) / geo(延伸) 
competitor_verified: '2026-08-30'   # 核实日期（深度分析确认）
```

- **回填**（scripts/backfill_competitor.py）:
  - 按真同类清单 12 个（direct）+ 4 个（geo）精确匹配案例库 id/name
  - 已移出的 5 个误判 → 标记 is_competitor: false（防未来再误判）
  - 幂等（已有标记不覆盖）

### ② merge_case_to_sub 代码层强校验（强制——不靠人记）

```
订阅前: 查案例库 is_competitor → true → 拒绝并提示
  （不再靠"人记得查黑名单文档"——代码强制）
选材链路同步:
  - 邮件收件人选择（email_screen_cases）: 输出过滤 is_competitor=true
  - 垂直文主角（SEO 选材）: 排除竞品（LeadSleuth 事故教训）
  - 敲门砖对象: 排除竞品
```

### ③ 新案例入库自动判定（补丁式——防未来新增竞品漏标）

```
case_discoverer/信息源插件入库时:
  规则判定（本地）: name/description 含 Reddit+lead gen/监控/线索/
    alternative 语义 → 标 is_competitor（补丁式——宁缺毋错:
    不确定留空, 由人工复核）
  quality_gate 同步: is_competitor 作为入库校验项之一
```

## 四、验收

| 项 | 标准 |
|---|---|
| ① 回填 | 12 direct + 4 geo 案例标 competitor=true; 5 误判标 false |
| ② 强校验 | merge_case_to_sub 对竞品案例返回拒绝（不建订阅）|
| ③ 自动判定 | 新入库含竞品语义的案例自动标（抽查）|
| ④ 选材链路 | email_screen/垂直文/敲门砖均排除 is_competitor=true |

## 五、红线保持

```
✅ 竞品监控（comp_01）不变——竞品识别 ≠ 不监控: 监控竞品情报仍进行
   （自动标记只影响"选材排除"——不建订阅/不发邮件/不当垂直文主角）
✅ 宁缺毋错: 自动判定不确定留空（人工复核）——不误伤非竞品
✅ 判断依据 = 官网实际定位（深度分析教训）——不按候选帖主题推断
```

## 六、与黑名单文档的关系

```
competitor-blacklist-20260827.md（人工文档）→ 保留作"决策记录 + 人工
  复核入口"; 数据底座以 is_competitor 字段为准（代码读字段非读文档）
  ——两者同步: 黑名单更新时同步回填案例库标记
```
