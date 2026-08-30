# vibedollar Free 档落地报告（2026-08-30）

> 范围：free 档口径统一 + 前端展示 + 交互修复 + 线上部署
> 状态：✅ 全部完成并上线（10 个提交，main 分支）

---

## 一、摘要

free 档从"隐性存在"（仅代码/文档提及）变为**用户在定价页与账户页可见、可用、可交互**的完整入口：

- **口径统一**：注册即用 free 档 = 30 条已交付线索/月 demo（订阅→领取→评分完整流程），觉得有用再升级。SKILL.md / llms.txt / pricing.html / account.html 四处一致。
- **展示落地**：pricing.html 补 Free 卡（Global + China 双面板）；account.html Pay 面板补 Free 卡并修复渲染错乱。
- **交互可用**：Free 卡点击可选中 + 就近提示"注册即得、无需付款"，付款按钮有 free 保护。
- **修复真根因**：Free 卡"点不了"的根因是 Cloudflare CDN 对静态资源缓存 30 天，与代码无关——已用 cache-busting 解决。

---

## 二、背景：free 档口径的确定（Welcome Credit 取消）

2026-08-30 上午完成 Welcome Credit 取消（`0c608e8`），free 档成为新用户默认入口：

| 维度 | 新口径 |
|---|---|
| 免费体验 | **注册即用 free 档**——30 条已交付线索/月 demo（订阅→领取→评分完整流程） |
| 订阅上限 | free 可订阅 2 个产品 |
| 领取上限 | 每批 20 条（claim 上限） |
| 超量 | 超过 30 条/月后从钱包按 $0.05/条扣费 |
| 升级 | 觉得有用再升级 Starter/Pro，或钱包充值 |
| 取消 | 付费套餐经支付平台取消（Creem 门户 / 微信支付管理）→ 到期降级 free → 线索保留 |

相关收尾提交：`0c608e8`（取消实施）、`43cb0f1`（清死代码 + 测试对齐 13 红→142 绿）、`26505cb`（孤儿常量清理）。

---

## 三、改动清单（按提交）

| # | 提交 | 文件 | 改动 | 目的 |
|---|---|---|---|---|
| 1 | `cfaec11` | `site/pricing.html` | 补 Free 档卡片（Global `$0/forever` + China `$0/永久`）+ meta/og/JSON-LD 三处同步 | 定价页展示 free 档（此前 SKILL/llms.txt 承诺了 free 但页面无卡——口径缺口） |
| 2 | `69bd482` | `site/account.html` | ① plans 只含 Free/Starter/Pro 三卡 ② Topup/pay-actions/qr/msg 移出 grid（原 plans 嵌到 L300 才闭合——渲染错乱根因）③ Starter 500→800 对齐代码 | 账户页与定价页口径一致 + 修复 Step 4 Pay 面板渲染错乱 |
| 3 | `0a7cf58` | `site/account.html` + `js/account.js` | ① CSS `.plan-card .price .per` 加间距（`$0forever`→`$0 forever`）② selectPlan 加 `free` 分支：点击提示 | Free 卡视觉与点击反馈 |
| 4 | `8e90482` | `js/account.js` | 卡片点击绑定抽为 `bindPlanCards()` 独立函数，init 最前执行（不依赖 mcp） | 防御：mcp-client 加载失败时卡片仍可点击 |
| 5 | `29c6da0` | `site/account.html` | 三个 script 引用加 `?v=20260830`（cache-busting） | **破 CDN 30 天缓存**——Free 卡点不了的真根因 |
| 6 | `40ce29d` | `js/account.js` + `site/account.html` | ① Free 卡点击给选中态（与 Starter/Pro 同款高亮）② payCreem/payWechat 加 free 保护（提示无需付款而非下单）③ `?v=20260830b` | Free 卡"可选择"直觉 + 防误付款 |
| 7 | `577b4a2` | `site/account.html` + `js/account.js` | 新增 `#free-hint`（卡片正下方），三处 free 提示全改显到此处；`?v=20260830c` | 提示位置——原 `#pay-msg` 在页面底部看不到 |

---

## 四、关键坑：Cloudflare CDN 缓存（真根因）

**现象**：Free 卡部署后用户强制刷新仍"点不了"。

**排查链**：
1. 先怀疑 mcp-client 加载失败 → mcp=null → 卡片事件未绑定（`bindEvents` 在 mcp 检查之后）——属实但非主因
2. 实测响应头：**`account.js` 的 `Cache-Control: public, max-age=2592000`（30 天）**；HTML 仅 `max-age=60`
3. 实测：部署新 JS 后，`curl`（含 `no-cache` 头）仍返回**旧版**——CDN 边缘缓存不回源
4. **加 `?v=` 版本参数 → 新 URL → 回源返回新版** ✓

**修复**：HTML 三个 script 引用加版本号 `?v=YYYYMMDDx`；HTML 60 秒过期，刷新即拿新引用 → 新 URL → CDN 回源。

**运维教训（必须遵守）**：
> 未来部署 `site/` 下任何 JS 改动，**必须同步更新 HTML 里的 `?v=` 版本号**，否则 CDN 会继续吐旧文件。

**可选优化（未做，待用户决定）**：把 VPS nginx 的 `/js/` 缓存头改短（如 `max-age=3600`），一劳永逸避免每次手动改版本号。

---

## 五、验证记录

| 项 | 结果 |
|---|---|
| 支付测试套件 | `pytest tests/` **142 passed / 0 failed**（13 红→全绿） |
| pricing.html 结构 | 8 卡片（4/面板×2）+ JSON-LD Free offer + em dash=0 |
| account.html 结构 | HTMLParser 标签配对无错 + em dash=0 |
| account.js | `node --check` ✓ |
| 公网 pricing | Free 卡 ×2（Global/China）+ "30 delivered leads / month" ✓ |
| 公网 account | plans 3 卡（含 Free）+ Starter 800 + topup/pay-actions 脱离 grid ✓ |
| 公网 JS 版本 | `?v=20260830c` 回源新版（free-hint ×5）✓ |
| 线上备份 | `pricing.html.bak_20260830` / `account.html.bak2_20260830` / `account.js.bak_20260830` 等 |

---

## 六、遗留项与建议

| 项 | 状态 | 说明 |
|---|---|---|
| **MCP HTTP 400** | 🔴 待排查 | 用户账户视图报 "Network error: MCP HTTP 400"（balance/quota 类接口）——与卡片无关，独立问题 |
| welcome_credit 残留 JS | 🟡 无害 | `account.js` L515 附近 `data-plan="welcome_credit"` 高亮逻辑被 `if(wcCard)` 空保护，无此卡时静默跳过；可顺手清理 |
| `PLANS` 常量含 welcome_credit | 🟡 无害 | `account.js` L34 `welcome_credit: { name: 'Welcome Credit', price: '$1.00' }`——仅影响 `?plan=welcome_credit` URL（走 VALID_PLANS 校验后无实际卡，安全） |
| nginx `/js/` 缓存头 | 🟡 建议 | 改短缓存（如 max-age=3600）避免每次部署手动改 `?v=` |
| Free 卡金额文案 | ✅ 完成 | `$0 forever`（间距已修） |

---

## 七、结论

free 档从"文档承诺、页面缺失"到"四处口径一致、两页可见、交互可用、线上稳定"，共 7 个前端/交互提交 + 3 个收尾提交。核心经验：**CDN 缓存是隐形杀手，静态资源部署必须 cache-busting**；**卡片类交互要就近反馈，别把提示藏在页面底部**。
