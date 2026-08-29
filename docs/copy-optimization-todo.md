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
✅ P1（08-30 完成）:
  ① pricing 正文 em 7→0 ✓  ② about 正文 em 12→0 ✓
  ③ account/upgrade em 7/2→0 ✓  ④ 注册/找回邮件——功能邮件
    （简单验证码——无 em dash——无需 humanizer）✓

✅ P2（08-30 完成）:
  ⑤ blog 旧文 10 篇 em dash 全清 ✓（标点微调——URL/内容不变——
     收录无忧）⑥ SKILL.md 全文 em dash 27→3（表格占位保留）✓

✅ P3（08-30 判定——保留）:
  ⑦ README 中文 em dash 17——规范用法（解释/列举——非 AI tell）——保留
  ⑧ mcp-guide 内部——中文标点——保留
  ⑨ terms/privacy 合规——中性——保留
  中文 AI 味检查 0（值得注意的是/总而言之 等）——全部达标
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

## Review 补充（08-30 01:05——已处理）
（上轮 bash 反引号吞内容——重新补写）
⑩ 根目录 vibedollar-skill/SKILL.md 旧副本（08-20 中文——停更）vs
   publish/（08-30 英文——submodule 源）——差异 358 行——
   ✅ 确认 publish 为源 + 根目录标注 + README 链接改指 publish
⑪ MCP 返回 message（mcp_server.py tool message——对外运行时文本）——
   ✅ 扫描 9 处——2 处 em dash 清零——其余达标
   下轮检查项: 新增 MCP message 时 grep em dash/AI tell
