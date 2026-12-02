# 信息源官网 URL 提取修复方案（2026-08-29）

> 问题: Truebase 邮件收件人张冠李戴（truebase.com 认知科学公司 vs
> truebase.io GTM 平台）——根因是案例库官网 URL 丢失 → 下游猜域名
> 目标: 信息源插件提取官网 URL → 案例库 url 非空 → 邮箱探测基于正确官网
> 状态: **①②③④ 已实施（①③ = 3adb455; ② 存量回填 = 2026-08-29 VPS 全量
> 完成 — 215 回填, 263/486 非空; ④ 同名校验 = d8a6ee1）**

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

### ③ 邮箱探测流程改造 (消解 L3——不再猜域名)【已实施 + 用户定调强化】

```
现状: email_screen_cases.py 用产品名猜域名 → 抓邮箱 (错配源)
改后 (v2, 2026-08-29 ③): 邮箱探测基于 case.url (正确官网):
  - 案例库 url 非空 → 探测该官网 (email_enrich/email_screen 路径)
  - 案例库 url 空 → SKIP (不猜)
🔒 用户定调 (2026-08-29, Truebase 移除时): 
   "以后无法通过信息源-官网获得邮箱的不再通过其他方式弥补, 直接过滤掉"
   → legacy-guess 猜域名路径已从 email_screen_cases.py 彻底删除
   → 不找创始人 / 不用推断格式 (如 redacted@truebase.io) / 不人工弥补
红线: 宁缺毋错——猜域名产生的"看似有效实为错配"邮箱,
      比没有邮箱更危险 (发错公司 = 信誉损伤)
```

## 三、Truebase 收件人修正【已定调——直接移除】

```
✅ 事实: 订阅描述 (AI sales prospecting) + 候选 169 全对 → 对的是 truebase.io
❌ 邮箱错: inquire@truebase.com 属于认知科学公司 (Truth 符号系统)
🔒 用户定调 (2026-08-29): Truebase 直接移除——
   truebase.io 无公开销售邮箱 → 不找创始人/不用推断格式 (redacted@truebase.io)
   /不走表单/不走 InMail——信息源-官网拿不到邮箱 = 直接过滤
✅ 移除落地 (fef3efd):
   - W2 草稿 Email 1 删除 (错配教训归档)
   - email_screen_cases.py 删 legacy-guess (规则固化)
   - ⑤ 调研的替代路径全部废弃
✅ 错配根源已除: truebase.yaml url: https://truebase.io (回填正确)
```

## 四、验收

| 项 | 标准 | 状态 |
|---|---|---|
| ① 提取规则 | starterstory_provider 对 truebase 页面输出 url=truebase.io | ✅ 实测通过 |
| ① 写回 | truebase.yaml url: https://truebase.io | ✅ 实测通过 |
| ② 存量回填 | 434 空 url 中回填数 >300 (页面有 Visit 链接的) | ⚠️ VPS 全量完成: 215 回填 → 263/486 非空 (未达 300); 223 留空全为 starterstory 页面已移除 (实测 404), 宁缺毋错留空 |
| ③ 邮箱流程 | email_screen_cases 基于 case.url, url 空 → SKIP | ✅ 实测: Truebase→legal@truebase.io / StandOut CV→hello@standout-cv.com / url 空→SKIP |
| ③ 过滤规则 | 官网拿不到邮箱 → 直接过滤 (不猜/不找/不推断) | ✅ 用户定调 (fef3efd——legacy-guess 已删) |
| ④ 同名校验 | 邮箱域名 ≠ 官网域名 → 拦截 | ✅ 已实施 (d8a6ee1——自检 7/7 通过) |
| ⑤ 收件人修正 | Truebase 移除 (官网无邮箱 → 过滤) | ✅ 用户定调 (fef3efd) |

## 五、附加防护（防止再犯）

```
✅ 发前同名校验 (已实施 d8a6ee1): outreach_mail.py _domain_ok —
   收件邮箱域名 vs 案例库 url 域名必须一致 (不一致 → 拦截不发送)
   CLI 第 4 参传 product 触发; --self-test 7/7 通过
✅ 占位邮箱过滤: BLOCK 补 you@company / you@your / you@email (已实施)
✅ 过滤规则 (用户定调): 信息源-官网拿不到邮箱 → 直接过滤
   (不猜域名 / 不找创始人 / 不用推断格式——Truebase 教训固化)
✅ 邮箱-订阅关联 (email-sub-linkage-fix) 的 domain 列与此互补:
   - product_subs.domain = 官网域名 (现在有来源了——不再猜)
   - emails_by_sub JOIN 也基于真实官网
```

## 六、红线保持

- 订阅/素材操作只走公网 MCP (不变)
- 案例库 YAML 本地操作不受限 (信息源插件属本地层)
- 宁缺毋错: 猜域名产生的错配邮箱比没有邮箱更危险
