# Truebase 收件人错配调查报告（2026-08-29）

> 性质: 用户质疑收件人后调查——发现数据底座系统性缺陷（官网 URL 丢失 → 猜域名 → 同名错配）
> 状态: 调查完成; ①③ 已实施 (3adb455); ④ 同名校验 (d8a6ee1); ⑤ 调研 (faddea3);
>       ⑥ VPS 全量回填完成 (见验收 — 215 回填/263 非空)

---

## 一、事实链（全部实证）

### 1.1 存在两个同名 Truebase

| | truebase.com | truebase.io |
|---|---|---|
| 产品 | Truth——认知科学/信息架构符号系统（"classifying human understanding, chaos into order"）| AI GTM 代理平台（Wissam Tabbara——AI B2B prospecting）|
| 邮箱 | inquire@truebase.com | legal@truebase.io（唯一公开——法律用）|
| 与我们的相关性 | ❌ 无关（做知识表示, 非销售工具）| ✅ 正是订阅描述的匹配对象 |

### 1.2 错配链条

```
L1 源数据有官网: Starter Story 页面 <a href="https://truebase.io"
   title="Visit truebase.io">（实测 HTML——源数据正确）
L2 插件丢失: starterstory_provider 六区块只提取文本, 不提取官网 URL
   → 案例库 url: ''（实测 484 案例 434 个 url 空 = 90%）
L3 下游猜域名: email_screen_cases._domains("Truebase") 猜 .com 优先
   → 命中 truebase.com（同名不同司）
L4 抓错邮箱: inquire@truebase.com（认知科学公司——与订阅描述无关）
```

### 1.3 关键判断（用户确认）

- **订阅没错**: 描述（AI sales prospecting）+ 候选 169 条全部对口 truebase.io
- **错在邮件找错人**: 收件邮箱选了同名公司
- **根本解法**: 信息源插件提取官网 URL → 案例库 url 非空 → 邮箱探测基于正确官网（不再猜域名）

### 1.4 其他数据源现状（用户问"其他源有官网/邮箱吗"）

| 数据源 | 官网 URL | 邮箱 | 结论 |
|---|---|---|---|
| whatlaunched | ✅ 已提取 | ❌ 源不发布 | 官网可用 |
| starterstory | ❌ 丢失（本次修复）| ❌ 源不发布 | 页面有 Visit 链接, 现已提取 |
| failory | ❌ 存访谈页自身 | ❌ | 需另挖（有 founder 名可续）|
| sidehunt | ❌ 存详情页自身 | ❌ | L1 级 |
| growjo | ✅（收入验证用）| ❌ | 非邮箱用途 |

**结论**: 无任何源直接给邮箱——邮箱一律从官网探测。官网 URL 是唯一可靠桥。

---

## 二、已完成（本会话实施, 本地验证通过）

### ① starterstory_provider 提取官网 URL（已提交 3adb455）
- parse_sections 新增 website 提取: `title="Visit X"` href → `aria-label="Open X"` → 空不猜
- apply_to_case 幂等写回 case.url（空才补, enrichment.fields.url=ai_compiled）
- 实测: truebase.yaml url: '' → https://truebase.io ✅

### ③ email_screen_cases 改基于案例库官网（已提交 3adb455）
- 新增 _case_url(): 读 knowledge/cases/{id}.yaml url 字段
- 有 url → 探测官网邮箱; url 空 → 跳过不猜（宁缺毋错）
- BLOCK 补占位邮箱: you@company / you@your / you@email
- 保留 --legacy-guess（诊断用）
- 实测: Truebase → legal@truebase.io（域名对）; StandOut CV → hello@standout-cv.com; url 空 → 跳过 ✅

### 回填脚本 backfill_case_url.py（已提交 3adb455）
- 存量 url 空案例 → 抓 Starter Story 页面 → 提取 Visit 链接 → 写回
- 幂等/限速 1s/条/不猜; 本地 limit10 验证 5 个全正确域名
- **全量需 VPS 跑**（本地网络对 starterstory 部分超时, 拖慢全量）

---

## 三、待 agent 执行（④⑤⑥——已全部完成）

### ④ 发前同名校验（outreach_mail.py 加断言）— 已实施 d8a6ee1

```python
# outreach_mail.py send() 发送前:
# 邮箱域名 vs 案例库 url 域名必须一致 (传 product 参数触发)
# 不一致 → 拒绝发送 + 标记人工核实（不静默发）
# 例: inquire@truebase.com(域 truebase.com) vs case.url(truebase.io) → 拦截
# 实现: _domain_ok(to_email, product_name) + _domain_from_url (www/端口/路径剥离)
#       子域忽略: a@b.truebase.io 与 truebase.io 视为一致
#       无案例 url → 放行 (宁缺勿误伤)
# 自检: python outreach_mail.py --self-test (7 项全过)
# CLI: <to> <subject> <body> [product] — product 第 4 参触发校验, 旧用法兼容
```

### ⑤ Truebase 收件人修正 — 调研完成 faddea3（未找到公开邮箱 → 用户定调移除 fef3efd）

```
✅ 案例库 url 已修正 = truebase.io（错配根源消除）
⚠️ truebase.io 公开邮箱仅 legal@truebase.io（法律用——不宜发敲门砖）
⚠️ Wissam Tabbara（truebase.io 创始人 & CEO）公开邮箱: 未找到
   已查: 官网 (首页/contact 仅表单+占位邮箱, /privacy 仅 legal@) / Prospeo
   (格式推断 {first initial}@truebase.io → redacted@truebase.io, 未验证) / The Org /
   Crunchbase / aiHit / hunter.io / iVoox / Apple Podcasts / me.sh
   调研详情: docs/marketing/outreach-w2-draft-20260829.md 文末 ⑤ 节
🔒 用户定调 (fef3efd): 官网拿不到邮箱 → 直接过滤, 不找创始人/不用推断格式
   (redacted@truebase.io)/不走表单/不走 InMail — Truebase 从 W2 移除, 只发 Netcore
```

### ⑥ VPS 全量回填（② 的部署）— 已完成 2026-08-29

```
1. backfill_case_url.py 已 scp 部署到 VPS /opt/vibedollar/scripts/（与 deploy_material.sh 同方式;
   deploy.yml 确认无 case_sources/scripts 部署链——CI 只同步 knowledge/, 脚本链仍手动）
2. VPS 跑全量两轮: python scripts/backfill_case_url.py（PYTHONIOENCODING=utf-8, nohup 后台）
   第一轮: 回填 215 / 已有跳过 48 / 留空 223
   第二轮: 回填 0（223 全为持续失败——非瞬时）
3. 验收:
   - VPS 486 案例: url 非空 263（48 既有 + 215 回填）
   - 抽查 5 域名 curl -I 全 200: truebase.io / ticketnology.com / trackier.com / veed.io / upvoty.com
   - 回填结果已合并回本地 git（209 文件补 url, 0 冲突）→ 本地 264 非空
   - ⚠️ 未达 >300: 223 留空全部为 starterstory 页面已移除（实测 404:
     clickfunnels/cursor/coderpad/dailydev/countly/zm_rails/warmly 等）→ 无法提取 Visit 链接,
     宁缺勿误伤留空; 需其他源补（whatlaunched 已提取 / failory 有 founder 名可续挖）
4. 备注: 部分回填 url 是 App Store/Substack 等外部页（如 calbuddy→apps.apple.com）——
   与 starterstory Visit 链接一致, 下游邮箱探测无邮箱即跳过, 不产生错配
```

---

## 四、验收标准

| 项 | 标准 | 状态 |
|---|---|---|
| ① 提取规则 | truebase 页面 → url=truebase.io | ✅ 实测 |
| ② 存量回填 | VPS 全量回填 >300 | ⚠️ 263/486 非空 (回填 215; 223 留空=starterstory 页面已移除 404) |
| ③ 邮箱流程 | email_screen 基于 case.url, url 空跳过 | ✅ 实测 |
| ④ 同名校验 | 邮箱域名 ≠ 官网域名 → 拦截 | ✅ d8a6ee1 (self-test 7/7) |
| ⑤ 收件人修正 | Truebase → truebase.io 创始人邮箱 | ⚠️ 未找到公开邮箱 (保持待定, W2 只发 Netcore) |

---

## 五、红线保持

- 订阅/素材操作只走公网 MCP（不变）
- 案例库 YAML 本地操作不受限（信息源插件属本地层）
- 宁缺毋错: 猜域名产生的错配邮箱比没有邮箱更危险
- 邮件 ≤5/周 + 全个性化（不变）
