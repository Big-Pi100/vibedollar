# Agent 决策循环实测 — 工具审计字段缺口记录（2026-09-08）

> 来源：vibedollar-skill "Agent decision loop" 在订阅 345 的干净上下文验收（子 agent
> 执行 round 1，审计日志 `_tools/p3work/agent_345_round1.json`）。子 agent 报告两处
> 工具/文档缺口。本文只记录字段化建议，供后端排期；不做本文件外的代码改动。

## 缺口 1：`vibe_keywords.n_rejected` 跨评分者累计，无法区分"本 agent 的拒绝"

- **现象**：决策表 row-1（0 delivered + ≥2 rejected → retire）本意是"你的评分反馈
  最强"；但 `n_rejected` 是 `lead_pool.status='rejected'` 全量累计（任何评过该订阅的
  人/编排器都会累加），不是本次评分会话专属。
- **实测处理（文档层已补）**：SKILL.md/zh-CN row-1 与 Plan-A 已加一句 —— 分不清来源时
  让 `invalid_sample` 仲裁：跨主题垃圾 = 噪声词可 retire；本领域内合理却被拒 = 疑似
  误判 → `vibe_recover_lead` 恢复，不凭它 retire。（文档可解，未改后端）
- **后端可选改进**：`vibe_keywords` 每词增加"近 N 天 rejected 数"（或按 scoring_feedback
  的 consumed 会话分组），让"本轮/近期我的反馈"与历史累计可分离。若做，决策表 row-1
  可收紧回"你的评分 ≥2"，不需 invalid_sample 兜底。

## 缺口 2：`vibe_opt_log` 无 n_rejected 入参

- **现象**：mcp_server `vibe_opt_log(subscription_id, outcome, reason, n_new_kw, n_replaced)`
  （~line 1982）入参无 n_rejected / 无"退役词的拒数"字段；INSERT 也只写
  n_new_kw / n_new_sub / n_replaced。retire 事件的"为什么退（拒了多少）"只能塞进
  `reason` 文本，审计事件不可字段化聚合（如"按拒数分布看退役质量"）。
- **建议**：加可选 `n_rejected` 入参 + optimize_events 列（或复用 reason 限长扩展），
  使 `vibe_sub_health.last_opt` / 优化历史可按拒数统计。SKILL.md 侧同步把
  `vibe_opt_log(...)` 调用示例带上该字段（若入参存在）。

## 影响面与优先级

- 两个缺口都不阻塞决策循环运行（round 1 已完整 retire 6 噪声词并记录），属
  **可审计性增强**，非正确性缺陷。
- 建议随阶段 B（expand_sub/widen_pool 后端接口）一起排期，避免单独一次 mcp_server
  重启。
