# W3 邮件候选检查（2026-08-29——新过滤规则下）

> 背景: 用户定调"信息源-官网拿不到邮箱 → 直接过滤, 不弥补"后,
> 用新规则复核 W3 邮件候选（原冷门筛选第二批 8 个 + Netcore）
> 方法: email_screen_cases v2（案例库 url → 官网探测）
> 状态: 检查完成——发现衔接缺口（见下）

## 一、复核结果

| 候选 | 案例库 url | 官网邮箱 | 结论 |
|---|---|---|---|
| Gymdesk | 空 | - | ⏳ 等 VPS 回填(⑥)后再判 |
| Jennifer Maker | 空 | - | ⏳ 同上 |
| Live Tourney | 空 | - | ⏳ 同上 |
| Parseur | 空 | - | ⏳ 同上 |
| Puff Count | 空 | - | ⏳ 同上 |
| Kommodo | 空 | - | ⏳ 同上 |
| Marketing Max | 空 | - | ⏳ 同上 |
| **Netcore** | **空**（netcore_cloud.yaml url=''）| 未探测 | ⚠️ 见下 |

## 二、关键发现: Netcore 官网 url 缺失 → ④ 校验被绕过

```
❌ 事实: netcore_cloud.yaml url='' → _domain_ok 走"无法判断放行"
   → delight@netcorecloud.com 的校验形同虚设（虽有此前人工核实,
     但机制上没拦住——若邮箱错也会放行）
✅ 修复: Netcore 官网 url 回填 = https://www.netcorecloud.com
   → 同名校验真正生效（delight@ 域 netcorecloud.com 一致 → 放行;
     若错邮箱如 @netcore.io 则拦截）
📌 教训: ④ 同名校验依赖案例库 url 回填——
   url 空 = 校验绕过 = 回到"无防护"状态
   → VPS 回填(⑥)完成前, 发送前需人工确认案例库 url 已回填
```

## 三、W3 候选评估（机制视角）

```
✅ 候选池: 冷门筛选第二批 7 个（Gymdesk/Jennifer Maker/Live Tourney/
   Parseur/Puff Count/Kommodo/Marketing Max）——旧流程邮箱已找到,
   但需在案例库 url 回填后按新规则重新验证（原邮箱可能来自猜域名）
⚠️ 依赖: 全部依赖 VPS 全量回填(⑥)完成 —— 回填后才可跑 email_screen v2
🔒 规则: 回填后官网拿不到邮箱的 → 直接过滤（不再弥补）
📌 订阅池: 池 100/100 满——发一封退订一个再补位（滚动模型）
```

## 四、待办

```
① Netcore 官网 url 回填（netcore_cloud.yaml url: https://www.netcorecloud.com）
   —— W2 发送前必做（让 ④ 校验真正生效）
② VPS 回填(⑥)完成后: 重跑 email_screen_cases v2 → 7 候选重新判定
③ W3 邮件素材: 回填后官网有邮箱的候选 → 订阅候选充足 → 敲门砖模板
   （v4.4 骨架复用——每封 2 条可核验帖证据）
```

## 三、回填后重判（2026-08-29 21:50——email_screen_cases v2 实测）

```
有邮箱 6/27:
  Crisp: dpo@crisp.chat + security@crisp.chat（⚠️ 法律/安全邮箱——敲门砖不合适——标注）
  Kommodo: support@komododecks.com ✅（官网 kommodo.ai 首页公开——但域名≠官网域——见 ⚠️）
  Gymdesk: support@gymdesk.com ✅
  Truebase: legal@truebase.io（⚠️ 正确域名 truebase.io——但 legal 邮箱——敲门砖待定）
  StandOut CV / OutboundSync: 有邮箱（非 W3 候选——外部页 url 噪声——跳过）

W3 敲门砖候选（7 候选内通过）: Gymdesk + Kommodo（support@——匹配——敲门砖合适）
被过滤: Jennifer Maker/Live Tourney/Parseur/Puff Count/Marketing Max
  （url 空/官网无邮箱——宁缺毋错——规则固化）

下一步: Gymdesk/Kommodo 订阅（outreach 轨）→ 管线积累候选 → v4.4 敲门砖
  （2 条可核验帖证据）→ W3 发送
```

## 四、Review 发现（2026-08-29 复核——④ 同名校验误伤 Kommodo）

```
❌ 事实: Kommodo 官网 = kommodo.ai（已核实——AI screen recording/video-to-docs）
   但官网首页公开邮箱 = support@komododecks.com（不同域——创业公司常见）
   → ④ 同名校验（邮箱域 vs 官网域一致）会拦截:
     support@komododecks.com vs kommodo.ai → domain mismatch
❌ 影响: W3 发 Kommodo 时会卡在 domain mismatch（邮箱真实但被误伤）
✅ 根因: ④ 假设"官网域 = 邮箱域"——Kommodo 类（用不同域收件）不成立
📌 处理选项（待定——不阻塞 P1-3）:
   A. ④ 加白名单（komododecks.com 显式允许——人工核实后）
   B. ④ 降级为"警告不拦截"（邮箱来源=官网首页公开——可信）
   C. W3 发 Kommodo 前人工确认后临时绕过（一次性）
   注: 不改 ④ 的默认拦截（Truebase 教训——宁严勿松）;
   选项 A 最稳——白名单需人工核实邮箱确实来自官网
```
