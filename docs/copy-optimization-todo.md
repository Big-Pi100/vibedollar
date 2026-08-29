# 文案优化待办清单（2026-08-30 固化——下一轮别忘了）

> 用户要求: 记住需要优化文案的位置——下一轮优化时执行。
> 优化流程（固化——样板文/index 同标准）:
>   humanizer 双审查 → em dash 清零（硬约束）→ AI tell 清理
>   （uncomfortable truth/-ing/权威套话/三连/signposting）
>   → 关键词保留（find customers on Reddit 主词——SEO 不丢）
>   → 部署验证（curl 公网确认）

---

## ✅ 已优化（08-29/08-30——无需重复）

| 位置 | 优化内容 |
|---|---|
| SEO 样板文（blog） | humanizer v2（em dash 16→0 + 权威套话平实化）|
| site/index.html | em dash 20→0 + og/twitter title 同步 + 需求词 |
| site/llms.txt | 需求词（Reddit lead generation/prospecting/demand signals）|
| site/pricing.html | description 需求词（正文未查——见待办①）|
| site/about.html | description 需求词 + continuous lead generation（正文未查——见待办②）|
| README.md | 描述段需求词（全文未查——见待办⑦）|
| docs/mcp-service-guide.md | 核心价值行需求词（见待办⑧）|
| publish/vibedollar-skill/SKILL.md | 简介需求词（全文未查——见待办⑥）|

---

## ⏳ 待优化（下一轮——按优先级）

```
🔴 P1（对外可见——优先）:
  ① site/pricing.html 正文段（plan desc/note——em dash/AI tell 未查）
  ② site/about.html 正文段（H1/段落——em dash 未查——关键词已有）
  ③ site/account.html / upgrade-success.html（完全未检查——注册/成功页——
     用户流程触点——文案质量影响转化）
  ④ 注册/欢迎邮件模板（mcp_server.py 内——对外触达——em dash/AI tell 未查）

🟡 P2（对外——已发布/权衡）:
  ⑤ blog 旧文章 8 篇（b2b-leadgen/hookle/schedpilot/socialcal/
     posthive/f5bot-alternatives/gummysearch-alternatives/
     social-media-scheduling——发布时未过 humanizer——改动影响已收录——
     权衡后决定是否回溯优化）
  ⑥ SKILL.md 全文（简介已优化——其他段 em dash/AI tell——submodule）

🟢 P3（对外但风格中性/内部——酌情）:
  ⑦ README.md 全文（中文——em dash 是中文标点惯例——酌情不硬删——
     查权威套话/AI 词汇）
  ⑧ docs/mcp-service-guide.md 全文（内部参考——优先级低）
  ⑨ site/terms.html / privacy.html（合规文档——中性风格——一般不需 humanizer）
```

---

## 优化执行清单（下一轮跑）

```
1. 逐位置扫描: grep -o "—" 文件（em dash 计数）+ grep AI tell
   （uncomfortable truth|at its core|not only|dive in|testament|vibrant）
2. em dash 清零（句号/逗号/冒号——humanizer §14 硬约束）
3. 关键词核对（find customers on Reddit——不丢）
4. 部署 + curl 公网验证（?v=随机——防缓存）
5. 已发布内容（blog 旧文）改前权衡: 已收录排名 vs 文案质量——
   用户确认后动
```

---

*下次会话开头: 读本文件 + 执行 P1（pricing/about/account/邮件模板）*
