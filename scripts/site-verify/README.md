# site-verify —— 站点头less Chrome 验证工具

静态审计（`scripts/csp_audit.py`、`scripts/check_asset_versions.py`）看不到的东西，靠这组工具：
**真实浏览器里跑一遍，看有没有 CSP 违规、JS 异常，以及改造前后样式是否逐元素一致**。
2026-09-11 收紧 CSP 时，正是它抓出了两件只靠读代码发现不了的事：

1. 第一版 CSP 把 **Cloudflare Web Analytics beacon** 拦掉了（CF 会往 HTML 注入脚本）；
2. 工具类 `!important` 压住 JS 的 CSSOM 切换 → **定价页 CNY 选项卡、app 认证侧栏点不开**。

## 依赖

```bash
cd scripts/site-verify
npm install                # 只装 ws（无构建、无原生依赖）
pip install opencv-python-headless   # 只有 qr_check.js 的截图反解需要（Python 侧）
```

Chrome 路径写在各脚本顶部的 `CHROME` 常量里（默认 Windows 的
`C:\Program Files\Google\Chrome\Application\chrome.exe`），换机器时改这一行即可。

## 工具

| 脚本 | 作用 |
|---|---|
| `csp_browser_check.js <out.json> <url…>` | 每页收集 CSP 违规 / JS 异常 / 控制台错误 + 关键功能探针（语言、主题、i18n 填充数、面板状态） |
| `style_snapshot.js <out.json> <url…>` | 逐元素抓计算样式（40 项属性）快照；会把语言钉死为 `en` 并等 `document.fonts.ready`，保证可比较 |
| `style_diff.js <before.json> <after.json>` | 比较两份快照：忽略 class 字段（改造本身会改 class），只比 标签+id+计算值 |
| `functional_check.js <apiKeyFile>` | 交互回归：定价 Global/China 切换、app 认证侧栏可见、account 带真 key 显示账户面板、upgrade-success 徽章 |
| **`app_ui_check.js [url]`** | **app 端 UI 回归（打桩 MCP 客户端，2026-09-11）**：不需要真 key、不花额度、不碰生产 —— 桩掉 `window.McpClient` 后走真实登录流程，断言 ① 打开订阅默认落「待评分」② 搜索面为空时阻断原因可见 ③ 按简介搜索出结果（含简介/体量占位）④ 加/删搜索面 ⑤ 有未标记判定时禁止再领 ⑥ 提交判定发出 ⑦ 0 JS 异常。前置：本地静态服务（`cd site && python -m http.server 8899`） |
| **`find_unfilled_i18n.js <url>`** | **找出 `data-i18n` 占位没被填上的元素**（语言系统只填有定义的键）—— 比只看"填充数/总数"更能定位缺哪个键 |
| `qr_check.js <payload> [url] [--force-table]` | 渲染二维码并截图（canvas 与表格两条渲染路径）；截图用 OpenCV 反解，必须与原串一致 |

## 典型用法（改站前后各跑一遍）

```bash
cd scripts/site-verify
URLS="https://vibedollar.net/ https://vibedollar.net/pricing.html https://vibedollar.net/account.html \
https://vibedollar.net/app.html https://vibedollar.net/blog/ https://vibedollar.net/blog/reddit-customer-discovery-tools/"

# 改动前
node style_snapshot.js before.json $URLS
# 部署后
node style_snapshot.js after.json $URLS
node style_diff.js before.json after.json          # 期望：逐元素一致
node csp_browser_check.js after.json $URLS         # 期望：0 违规 0 异常
node functional_check.js ~/.credentials/vibedollar_api_key.txt
node qr_check.js "weixin://wxpay/bizpayurl?pr=TEST" https://vibedollar.net/account.html
```

## 注意

- 脚本会**自动取空闲调试端口**，并有 **180s 硬超时**（`_util.js`）。此前用固定端口 9333-9341：
  上一次异常退出残留的 Chrome 占着端口时，下一次会卡在等 DevTools 上直到外层超时 ——
  看起来像"功能测试挂了"，实际是端口冲突。现在冲突会自己绕开，真卡住会打印 `[TIMEOUT]` 并以 1 退出。
- 快照对比要**等字体加载**（脚本已处理）；否则 webfont/回退字体切换会让文本宽度抖动，看起来像回归。
- 页面里有异步内容（余额、订阅列表），所以先跑一次"改动前"再跑"改动后"、且都等同等时间，才可比。
- 改完 JS/CSS 记得 **`?v=` 要跟着变**（`scripts/check_asset_versions.py` 会拦），否则 Cloudflare
  缓存会让"已经部署"看起来像"没生效"。
