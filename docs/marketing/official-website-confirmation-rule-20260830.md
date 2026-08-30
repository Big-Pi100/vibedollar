# 官网确认规则（营销数据底座定位权威——2026-08-30）

> 决策（用户定调）: 官网是定位唯一权威源——无法确定官网的产品直接过滤
> 问题: 营销数据底座反复出现"定位错误沿链路扩散"——Truebase(猜域名)/
> Zyncli/Nektr(候选帖推断)/Kommodo(域名推断 Deck)——全是"非官网来源的
> 推断"混入链路
> 目标: 官网确认前置且强制——无法确定即过滤——从源头杜绝

---

## 一、规则（用户定调——三层）

```
① 官网优先从信息源提取（Starter Story / Product Hunt 等）——100% 可信
   ——信息源里的官网链接（如 Starter Story "Visit kommodo.ai"）直接作为
     官网，不猜
② 信息源无官网 → 「信息源产品描述 vs 疑似域名抓取描述」对比确认
   ——两源语义一致才确定官网（防猜错）
③ 无法确定官网 → 产品直接过滤（不抓邮箱 / 不订阅 / 不敲门砖——
   宁缺勿猜——彻底版）
④ 官网确认后 → 抓邮箱 → 订阅（描述=官网实证）→ 词表 → 候选 → 敲门砖
```

## 二、现状链路与断点（2026-08-30 核实）

```
✅ 信息源层（案例库入库）:
   - starterstory_provider 提取 Visit 链接 → case.url（L93-106——不猜）
   - 案例库 description = 信息源产品描述（Starter Story 汇编）
   - kommodo 实证: case.url=kommodo.ai ✓ / description="record their
     screens" ✓（信息源层对的）
❌ 订阅层（断点）:
   - 08-30 重建 6 订阅时——订阅描述用"人工/黑名单推断"
     （komododecks→Deck 演示文稿）——绕过案例库官网/描述
   - → 词表/候选/邮件全沿错误定位扩散（Kommodo 邮件说"做 PPT 替代"）
📌 根因: 案例库层规则已对（官网=信息源），但订阅层未强制"从案例库取"
```

## 三、机制固化（把规则接入链路）

```
① 订阅/重建时——product 描述来源 = 案例库（强制）:
   - case.url（官网——信息源 Visit 链接——100%可信）
   - case.description（信息源产品描述——对比基准）
   - 描述 = 官网 desc_fetch 抓取 + 案例库 description 对比一致后确定
     （用户规则②——两源语义一致才用）
② 冲突校验: 订阅描述 vs 案例库 description 语义差大 → 拒绝/告警
   （Kommodo: 案例库"录屏" vs 订阅"PPT" → 应拦——以案例库/官网为准）
③ 无官网/无法确定 → 产品过滤（不订阅——宁缺勿猜）
④ desc_fetch 只作"官网确认后补全描述"——不替代案例库权威
⑤ 信息源插件扩展: whatlaunched/sidehunt/failory 同样提取官网
   （Visit 链接/产品页 URL）——多源官网确认（用户规则②的"疑似域名
   对比"基础）
```

## 四、影响面评估（已核实）

```
✅ 当前保留订阅（Kommodo/Gymdesk/Netcore）官网已确认——无受影响
⚠️ 案例库 218/486 url 空——规则主要作用于"订阅选材"（冷门轨）——
   素材库（SEO 内容）不受影响（内容可不依赖官网确认）
⚠️ 冷门新品官网短/无 = 常态——过滤率会高——宁缺勿猜的正确代价
   （与其订阅错定位产品白烧词表/候选，不如过滤）
```

## 五、与历次误判同源教训（固化）

```
Truebase（猜域名 → .com 错配）: 官网未从信息源确认就猜
Zyncli/Nektr/RankedByAI/Scalestack/Voris（候选帖推断）: 定位非官网实证
Kommodo（域名推断 Deck → 邮件错定位）: 订阅描述绕过案例库官网
→ 共同根因: "非官网来源的推断"混入链路
→ 本规则: 官网 = 唯一权威源——无法确定即过滤——永久关闭推断漏洞
```

## 六、验收

| 项 | 标准 |
|---|---|
| ① 信息源提取 | starterstory Visit 链接 → case.url（已有 ✓）——whatlaunched 等扩展 |
| ② 对比确认 | 信息源无官网时——描述 vs 疑似域名抓取对比——一致才定 |
| ③ 无法确定过滤 | 无官网产品不进订阅（冷门轨选材过滤）|
| ④ 订阅描述强制 | vibe_subscribe product = 案例库官网/描述实证（非推断）|
| ⑤ 冲突校验 | 订阅描述 vs 案例库 description 冲突 → 拒绝/告警 |
| ⑥ Kommodo 修正 | ✅ **已完成（2026-08-30）**: 退订 290（Deck 错误描述）→ 重订 293（kommodo.ai 录屏定位）——描述 = 官网实证 "AI screen recorder: unlimited recording, AI transcription, auto-generated step-by-step guides and SOPs"——后台重新积累 |
