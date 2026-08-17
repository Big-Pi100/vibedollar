# vibedollar 全项目 Review 汇总报告

> 审查时间：2026-08-13 15:40-16:10
> 审查范围：核心代码 / 支付链路 / 安全隐私 / 文档一致性 / 生产环境（五路并行）
> 报告来源：docs/review-core.md · review-pay.md · review-sec.md · review-ops.md · review-docs.md

---

## 一、总体结论

| 维度 | 结论 |
|------|------|
| 核心代码 | 计费口径（$0.05/条线索）与配额 clamp 设计正确；**记账双写 = 账实不符** |
| 支付链路 | 验签/幂等/金额核对扎实；**Creem 金额单位未验证 + 测试 token 泄漏 = 资金风险** |
| 安全隐私 | 鉴权/限速/脱敏大部分到位；**公开历史残留内部域名 + 磁盘真密钥 = 隐私红线** |
| 文档 | 大部分已同步；guide/README 过时已修，**免费档口径矛盾待产品决策** |
| 生产环境 | 服务健康、代码 100% 同步；**internal token 三处不一致 = 下一次支付即爆** |

**结论：技术可用、架构合理，但存在 6 项 P0（其中 4 项是资金/密钥级），修复前不宜全量开放充值或对外放量。**

---

## 二、P0 问题（上线阻断，6 项）

| # | 问题 | 来源 | 影响 |
|---|------|------|------|
| P0-1 | **usage_log 超量双写**：_charge + _log_usage 各写一行 → SUM(cost) 翻倍、aux 配额 +2 | core+ops 实证 | 对账失真（实扣 $1.5 库记 $3.0）|
| P0-2 | **Creem topup 实付金额单位未验证**：若返回"分"→ $1 实付入账 $100（100×）| pay | 免费资金通道 |
| P0-3 | **PAY_TEST_TOKEN 生产非空 + 明文文件**：¥0.01 可买任意档位 | sec+pay+ops 三路 | 资金漏洞（生产已有 1 笔 ¥0.01 starter 实单）|
| P0-4 | **公开仓库 git 历史残留 keyievolution.fun**（f6fb372 前）| sec | 隐私红线（CoEvo 关联暴露）|
| P0-5 | **磁盘留存真实密钥**：vibedollar.pem.LEAKED / SSH 私钥 / .test_token | sec | 密钥泄漏风险 |
| P0-6 | **VIBEDOLLAR_INTERNAL_TOKEN 三处不一致** → 下一次支付回调 401，用户付款不入账 | ops | 支付即爆 |

---

## 三、P1 问题（高优先，10 项）

| # | 问题 | 来源 |
|---|------|------|
| P1-1 | knowledge/cases 超量"先扣费后执行"→ 查询失败仍扣 $0.05 | core |
| P1-2 | 余额扣减非原子（TOCTOU）→ 并发负余额；配额 check-then-insert 并发超发 | core |
| P1-3 | mcp_server 无 busy_timeout/WAL → 并发写抛 database is locked | core |
| P1-4 | pipeline.py 硬编码 DeepSeek key（已进 git）+ vibe_reddit(product) 调 vibedollar 侧 LLM 破 BYOK | core |
| P1-5 | 微信回调业务失败 → 订单永久卡死（SUCCESS+tier_applied=0 无重试）| pay |
| P1-6 | Creem topup 双事件双入账（checkout.completed + subscription.active 不同幂等键）| pay |
| P1-7 | subscription.update 触发 set_tier 无条件 +1 月（非续费事件免费顺延）| pay |
| P1-8 | internal add_credit 无金额上限（≤200 兜底缺失）| pay |
| P1-9 | api_keys.tier 单字段被多渠道覆盖（pro 付费得 starter）| pay |
| P1-10 | GET /creem/checkout api_key 进 URL → 日志/历史泄漏（生产已 7 条）| sec+pay+ops |

---

## 四、P2 问题（低优先，精选 12 项）

1. 邮箱枚举（已注册邮箱响应可枚举）
2. 验证码/api_key 明文存储（DB + 邮件）
3. /privacy.html /terms.html 线上 404（页脚断链）
4. nginx 配置与仓库漂移（$uri.html、/api/mail/ 反代未入仓库）
5. vibe_verify 并发同邮箱多 key（email 无 UNIQUE）
6. 验证码锁定可被 vibe_register 重置绕过
7. vibe_cases 全量 max_results 无上限
8. geo JSON-LD `</script>` 注入
9. 前端无 CSP；MCP /mcp 未启用 Host 校验
10. 订单轮询无鉴权
11. 微信退款/非 SUCCESS 事件静默 200 无留痕
12. SSH 公网爆破迹象 → fail2ban + 禁密码

---

## 五、文档一致性（review-docs）

- ✅ 已修：mcp-service-guide.md 全面重写（v1.5）、pricing China tab / account.html 计费口径（$0.05/条线索）、根 README 关键事实
- ⏳ **待产品决策**：SKILL "注册不送额度" vs README "Free 档 3 线索" 矛盾——代码 TIERS free 仍保留 3 线索配额；需拍板：保留免费档（改 SKILL 口径）还是取消（改代码+全文档）
- ⏳ 待修：docs/web-selfservice-design 残留 pay.keyievolution.fun（内部文档）、案例数口径不一（452/470/484）、llms.txt 定价不全、terms.html "per-call rate" 不准确

---

## 六、修复优先级与建议

### 第一批（立即，资金/密钥级）—— 需用户确认后执行
1. **统一三处 VIBEDOLLAR_INTERNAL_TOKEN** → 重启三服务（P0-6，防支付即爆）
2. **生产清空 PAY_TEST_TOKEN + 删明文 + 人工核账 deploy-verify2 订阅**（P0-3）
3. **修复 usage_log 双写**（_charge 不再写 usage_log，由 _log_usage 单行记账）+ 校正历史数据（P0-1）
4. **删磁盘密钥文件 + 轮换 SSH 密钥**（P0-5）
5. **公开仓库 filter-repo 重写历史**（P0-4）——需确认
6. **Creem topup 金额单位 sandbox 实测 + internal 金额上限 ≤200**（P0-2/P1-8）
7. **确认主仓库 private**（P0-3 附）——需用户一句话确认

### 第二批（高优先）—— P1-1~P1-10
订单恢复机制、topup 幂等强化、set_tier 周期权威、tier 只升不降、GET→POST、并发原子化、WAL、密钥去硬编码

### 第三批（排期）—— P2 项 + 文档决策项

---

## 七、需要用户决策的 4 件事

1. **主仓库（Big-Pi100/vibedollar）可见性**：是 private 吗？（P0-3 附，一句话确认）
2. **免费档去留**：保留"Free 3 线索/月"（改 SKILL 口径）还是纯付费取消（改代码）？（当前 SKILL 与 README 矛盾）
3. **公开历史处理**：filter-repo 重写（保留 star）还是弃库重建？（P0-4）
4. **密钥轮换授权**：删 pem/SSH 私钥/.test_token + 换 SSH 密钥？（P0-5，破坏性操作）
