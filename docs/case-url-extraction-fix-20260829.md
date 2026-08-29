# 信息源官网 URL 提取修复方案（2026-08-29）

> 问题: Truebase 邮件收件人张冠李戴（truebase.com 认知科学公司 vs
> truebase.io GTM 平台）——根因是案例库官网 URL 丢失 → 下游猜域名
> 目标: 信息源插件提取官网 URL → 案例库 url 非空 → 邮箱探测基于正确官网
> 状态: **①③ 已实施（3adb455——本地验证通过）; ② 存量回填待 VPS 跑全量**

---

## 一、问题链（已全部实证）

```
L1 源数据有官网: Starter Story 页面 <a href="https://truebase.io"
   title="Visit truebase.io">（h1 旁外链图标——2026-08-29 实测 HTML）
   whatlaunched_provider 也已提取 url ✓
L2 信息源插件丢失: starterstory_provider parse_sections 六区块只取
   文本 (Overview/Revenue/Monetization/Growth/Founders/Tools),
   不提取官网 URL → 案例库 url: '' 
   → 实测: 484 案例中 434 个 url 为空 (90% 缺口)
L3 下游被迫猜域名: email_screen_cases._domains("Truebase") 猜
   truebase.com 优先命中（同名不同司）→ 抓错邮箱
   → 订阅描述 (sales prospecting) 是对的——匹配的候选也全对——
     错在收件人邮箱
```

## 二、修复方案（3 步——根治 L2, 消解 L3）

### ① starterstory_provider 提取官网 URL（核心）

```python
# parse_sections 增加: 提取 h1 旁外链 (官方官网)
# 结构 (2026-08-29 实测):
#   <a aria-label="Open truebase.io" href="https://truebase.io"
#      title="Visit truebase.io">
# 规则: href 满足 "title=Visit" 或 "aria-label=Open" 或
#       href 含 "truebase.io" 等 → 取 href 作为 case.url
m = re.search(r'title="Visit\s+([^"]+)"[^>]*href="(https?://[^"]+)"', html)
# 或按 aria-label: re.search(r'aria-label="Open\s+([^"]+)"[^>]*href="([^"]+)"')
```

- **fallback**: 无 Visit 链接 → 保持空 (不猜——宁缺毋错)
- **写回**: apply_to_case 补 `url` 字段 (幂等——空才补)
- **enrichment.fields.url**: status=ai_compiled / source=starter_story

### ② 存量回填: 官网 URL 批量补 (434 空 → 非空)

```
scripts/backfill_case_url.py:
  对 knowledge/cases/*.yaml 中 url 为空的: 抓 starterstory 页面
  (slug=文件名) → 提取 Visit 链接 → 写回 url
  限速 1s/条 + 只补空值 (幂等)
  → 预计 434 条中大部分可回填 (页面有 Visit 链接的)
```

### ③ 邮箱探测流程改造 (消解 L3——不再猜域名)

```
现状: email_screen_cases.py 用产品名猜域名 → 抓邮箱 (错配源)
改后: 邮箱探测基于 case.url (正确官网):
  - 案例库 url 非空 → email_enrich.py 直接探测该 url (已有工具 ✓)
  - 案例库 url 空 → 跳过 (不猜——人工补 url 或标记待办)
  - email_screen_cases 加 --from-case-url 模式: 读案例 url → 探测
    (替代 _domains 猜测)
红线: 宁缺毋错——猜域名产生的"看似有效实为错配"邮箱,
      比没有邮箱更危险 (发错公司 = 信誉损伤)
```

## 三、Truebase 收件人修正（本方案落地前先止血）

```
✅ 事实: 订阅描述 (AI sales prospecting) + 候选 169 全对 → 对的是 truebase.io
❌ 邮箱错: inquire@truebase.com 属于认知科学公司 (Truth 符号系统)
修正:
  - truebase.io 公开邮箱仅 legal@truebase.io (法律用——非销售收件)
  - 创始人: Wissam Tabbara (podcast/GoGloby 可查——AI B2B prospecting)
  - 路径: 官网表单 / LinkedIn / GitHub (paul-go 是 truebase.com 的——
    别混) → 人工找 truebase.io 创始人邮箱
  - 找到前: W2 只发 Netcore (C 方案止血——本周 1/5 封)
```

## 四、验收

| 项 | 标准 | 状态 |
|---|---|---|
| ① 提取规则 | starterstory_provider 对 truebase 页面输出 url=truebase.io | ✅ 实测通过 |
| ① 写回 | truebase.yaml url: https://truebase.io | ✅ 实测通过 |
| ② 存量回填 | 434 空 url 中回填数 >300 (页面有 Visit 链接的) | ⏳ 本地 limit10 验证 5 个正确; 全量 VPS 跑 |
| ③ 邮箱流程 | email_screen_cases 不再猜域名——基于 case.url | ✅ 实测: Truebase→legal@truebase.io (域名对) / StandOut CV→hello@standout-cv.com / url 空→跳过 |
| ④ 错配归零 | 同名校验: 邮箱域名 = 官网域名 (发前检查加断言) | ⏳ 待发前检查补 |

## 五、附加防护（防止再犯）

```
✅ 发前检查加"同名校验" (outreach 邮件发送前):
   - 收件邮箱域名 vs 案例库 url 域名必须一致 (truebase.com ≠ truebase.io → 拦截)
   - 不一致 → 标记人工核实 (不静默发)   ← 待补进 outreach_mail.py
✅ 占位邮箱过滤: BLOCK 补 you@company / you@your / you@email (已实施)
✅ 邮箱-订阅关联 (email-sub-linkage-fix) 的 domain 列与此互补:
   - product_subs.domain = 官网域名 (现在有来源了——不再猜)
   - emails_by_sub JOIN 也基于真实官网
```

## 六、红线保持

- 订阅/素材操作只走公网 MCP (不变)
- 案例库 YAML 本地操作不受限 (信息源插件属本地层)
- 宁缺毋错: 猜域名产生的错配邮箱比没有邮箱更危险
