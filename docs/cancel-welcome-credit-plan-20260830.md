# 取消 Welcome Credit 方案（2026-08-30）

> 决策（用户定调）: Welcome Credit 取消——注册后 free/starter/pro 三选一
> ——常规 SaaS 模式（无"二次付费解锁测试额度"门槛）
> 问题: ①免费用户无法体验完整功能（文档误导 + 30 条后撞付费墙）
>      ②支付门槛挡真实用户注册（付 ¥0.01/$1 解锁测试额度——反常规）

---

## 一、现状（Welcome Credit 是什么——2026-08-30 核实）

```
Welcome Credit = 独立支付渠道 + 独立订单类型 + add_credit 限次:
  - 付 ¥0.01（微信）/$1.00（Creem）→ 得 $1 钱包额度（credit_usd +1.0）
  - 用于 Reddit 线索超量扣费（$0.05/条——free 档 30 条用完后的
    "继续体验通道"）
  - 实现面: Creem plan + 微信 tier + webhook 分流 + add_credit
    限次（UNIQUE(api_key, credit_type)）+ 人工退款约定
  - 本质: 一个"付 1 分钱解锁 $1 测试额度"的钩子

问题:
  ① 双重门槛——free 档 30 条 demo 后要付费才有 $1 继续
  ② 挡真实用户注册（为"测试"付钱反常规）
  ③ 与 free 档功能重叠（free 本就能体验完整流程）
```

## 二、方案：取消 Welcome Credit——free/starter/pro 三选一

### 核心逻辑（常规 SaaS 模式）

```
注册 → free 档（30 条/月 demo——体验完整流程）
体验完 → 三选一:
  Starter $39/mo（800 线索）/ Pro $79/mo（3000 线索）/ Wallet Top-up
free 用完 → "Insufficient credit - please top up"（用户自己决定）
→ 无"付费解锁测试额度"中间层
```

### 实施（3 步）

```
① 服务端（禁 welcome_credit 入口）:
   - Creem checkout_service ALLOWED_PLANS 移除 welcome_credit
   - 微信 order_service tier 白名单移除 welcome_credit
   - webhook 分流保留（存量订单仍处理——防已购用户失效）
   - add_credit 保留（Wallet Top-up 用——credit_type="" 路径）

② 前端/文档（移除 Welcome Credit 展示）:
   - pricing.html: 删 Welcome Credit 卡（保留 Starter/Pro/Wallet Top-up）
   - account.html: 删 welcome_credit 档位
   - SKILL.md / mcp-service-guide.md / README: 删 "另有 $1 Welcome Credit"
     → 改 "注册即用 free 档（30 条/月 demo）——升级 Starter/Pro 或充值"

③ free 档体验修正（配合——解决"无法体验完整功能"）:
   - 文档口径修正: "free 档注册即用——30 条/月 demo——体验完整流程
     （订阅→候选→评分）——觉得有用再升级"（不再说"需付费解锁数据工具"）
   - 评估: free 档订阅数 1→2（可选——让用户测 2 个产品再决定升级）

### ②b 取消订阅入口（方案 A——文档指引——2026-08-30 补充）

```
现状核实:
  ✅ 产品订阅退订（vibe_unsubscribe——MCP 工具）——用户可调
     "取消订阅（已积累线索保留）"——退 Reddit 产品监控
  ⚠️ 付费套餐（Starter/Pro）自助取消: 无 vibedollar 侧入口——
     入口在支付平台（Creem 客户门户 / 微信支付管理）——
     webhook 已能处理取消事件（canceled/scheduled_cancel → 标
     cancelled——tier 保留到 period_end——到期降级 free）

补（方案 A——零代码——合规指引）:
  ① SKILL.md 取消说明补全:
     - 产品订阅: vibe_unsubscribe（已有）
     - 付费套餐: "Starter/Pro 通过支付平台取消（Creem 客户门户 /
       微信支付管理）——取消后保留到当前周期结束——到期自动降级
       free——线索保留"
  ② account.html / mcp-service-guide: 同口径（"如何取消订阅"一节）
  ③ 目的: 合规满足（用户知道怎么取消——消费者保护）——
     不新增自助工具（方案 B 重——Creem/微信取消 API 复杂——暂不做）
```

## 三、验收

| 项 | 标准 |
|---|---|
| 入口禁 | 传 welcome_credit plan/tier → 拒绝（400）|
| 存量兼容 | 已购 welcome_credit 用户额度保留（credit_logs 不删）|
| 文档干净 | pricing/SKILL/guide 无 Welcome Credit 残留 |
| free 体验 | 注册即用 30 条 demo——文案正确引导升级 |
| 取消指引 | SKILL/account 注明"付费套餐经支付平台取消——到期降级 free——线索保留"（产品订阅 vibe_unsubscribe 已有）|

## 四、风险与缓解

```
✅ 白嫖风险: free 档 30 条/月 + 邮箱/IP 注册限制（已有）——可控
⚠️ 存量 welcome_credit 用户: 额度保留——不影响
⚠️ 已购重复退款约定: 取消后不再触发（入口禁了）
📌 与 topup 区分: Wallet Top-up（任意金额充值）保留——
   它是有价值的（自由充值超量用）——只取消"$1 测试额度钩子"
```

## 五、为什么这样更优（vs 保留）

```
✅ 常规: 注册→试用→升级（无中间付费解锁层——用户心智清晰）
✅ 降摩擦: 真实用户零付费体验完整流程——转化阻力小
✅ 简化: 支付面少一个 plan/tier/分流分支——维护成本降
⚠️ 损失: $1 钩子的"低门槛付费测试"转化——但那是反常规的
   （真实用户不想要"付钱才能试"）
```

## 六、Review 补充（2026-08-30——4 点纳入实施）

```
✅ 前提核实（Review 确认）:
   - free 档 SUB_LIMITS free=1——free 用户能订阅 1 个产品——
     "体验完整流程（订阅→候选→评分）"成立 ✓
   - welcome_credit 实现面 = Creem（WELCOME_CREDIT_PLAN + variant
     白名单）+ 微信（WELCOME_CREDIT_ORDER_TYPE + 人工退款）——准确
   - 存量兼容: webhook 分流保留（存量订单）+ add_credit 保留
     （Top-up——credit_type="" 路径——两个 credit 通道不混）✓

🟡 实施时纳入（4 点）:
   ① 推广文档同步: 官网/README/SKILL 免费档描述"注册即用 30 条 demo"
      ——与推广获客文案一致（实施时同步改——防免费档口径不一致）
   ② 逐处确认展示点: pricing.html 是否有 Welcome Credit 卡?
      account.html 档位列表——逐处 grep 确认再删（防残留）
   ③ free 档成本观察: 30 条 demo 若用户评 relevant——服务端 LLM 成本
      = 30 条/月 × free 用户数——邮箱/IP 限制已防滥用——
      实施后观察 1 周 free 转化率
   ④ 超量引导明确（Review 修正——双选项）: free 30 条用完 →
      "配额已用完 且 钱包余额不足"——引导明确两个选项:
      ① 升级订阅套餐（Starter $39/Pro $79——配额提升——长期需求）
      ② Wallet Top-up（任意金额充值——按量 $0.05/条——临时需求）
      ——套餐升级路径已验证通（set_tier 链路成熟: 支付→webhook→
        置tier→tier_applied——只升不降/幂等/失败补偿全有测试覆盖）——
        双引导成立（非仅 Top-up——用户修正）

## 七、升级路径核实（2026-08-30——套餐升级通吗? 通 ✓）

```
完整链路: 用户付 Starter/Pro → Creem checkout webhook / 微信 pay
  notify → 验签+金额核对 → internal_api set_tier（provider 显式）→
  api_keys.tier 更新（只升不降）→ 订单 tier_applied=1 → 前端轮询确认
测试覆盖（成熟）:
  ✅ 只升不降（pro→starter 拒绝）
  ✅ 跨渠道不降级（wechat pro + creem starter → 保持 pro）
  ✅ 幂等（同单重复回调不重复置）
  ✅ 失败补偿（NEED_RETRY + 轮询恢复 + reconcile_orders 兜底）
  ✅ 升级路径（free→starter ✓ / starter→pro ✓）
超量返回现状（mcp_server L1118-1119）:
  "配额已用完 ({used}/{qty}) 且钱包余额不足 — 请充值或升级套餐"
  ——已含双引导 ✓——取消 Welcome Credit 后保持（指向 Top-up + 套餐）
```
```
