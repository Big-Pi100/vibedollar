# guard connection pool exhausted 根因调查报告（2026-08-27 23:59）

> 状态：**待审批修复**——根因已实锤，方案见 §5

## 1. 现象

- guard（commitment_guard）**连续 4 次失败**（22:24/22:55/23:25/23:58，30min 节奏 100%）
- 连带 guard_account 停摆（21:53 后无记录）
- 巡检日志：`[optimizer] LLM 优化失败: connection pool exhausted`

## 2. 证据链

```
21:45 部署（词驱动恢复）→ 每 30min 116 订阅 LLM 打分
  → 调用量暴涨: LLM 成本 ¥85.98/日 / 15,308 次（08-25 峰值 ¥47.03 的 1.8 倍）
  → pipeline 23:25 skipped=1（PIPELINE_TIMEOUT_SEC=300 超时——词驱动循环接近 5min 上限）
  → guard 紧随 pipeline（同轮 pipeline 成功 → guard 失败）→ 调 optimize_product（LLM 扩词）
  → err = "connection pool exhausted" × 4
```

## 3. 代码核查（llm.py call_llm）

```python
r = requests.post("https://api.deepseek.com/...", ...)  # 模块级 requests（无本地连接池）
...
except Exception as e:
    if attempt < 2: time.sleep(5)   # 3 次重试
    else: return {"error": str(e)}  # ← "connection pool exhausted" 从这返回
```
- 用 **requests 模块级调用**（每次新建连接，无本地池）——排除"本地连接池"
- **不检查 HTTP status_code**——"connection pool exhausted" 来自 `str(e)`（异常消息）
- 结论：异常消息来自 **DeepSeek API 服务端返回/连接层**——**调用量暴涨（15,308 次/日）触发的服务端过载**（词驱动恢复的规模副作用）

## 4. 根因定性

| 层 | 判断 |
|---|---|
| 直接 | guard 调 LLM 扩词撞 DeepSeek 端过载（connection pool exhausted）→ 整轮 guard 失败 |
| 根因 | **词驱动恢复 → 116 订阅全量打分 → 调用量 1.8× 峰值 → API 过载**（用户 review 判断正确） |
| 连带 | guard_account 随 guard 主循环失败中断；words 未跑（21:47 后）同期 |

## 5. 修复方案（待审批）

| 选项 | 内容 | 影响 |
|---|---|---|
| **A. guard 降级（建议先做）** | guard 主循环入口 try/except：连接池/LLM 错误 → 记录 + 本轮跳过（guard_account 不连带）——单次失败不再整轮挂 | 防御性，低风险 |
| **B. 打分预算控制** | 词驱动 pipeline 每轮打分数量上限/并发限制（结合 P1-2 预警）——从源头降调用量 | 治本，中改动 |
| **C. call_llm 重试增强** | 429/5xx 响应识别 + 指数退避（当前无 status_code 检查） | 增强，低风险 |

**建议**：A（立即——guard 恢复）+ C（顺手——错误识别更准）+ B（观察成本收敛后评估——若打分收敛可不做；不收敛再做预算）

## 6. 待确认
1. 是否实施 A+C（guard 降级 + call_llm 错误识别）？
2. B（打分预算）现在做 or 观察一轮（候选重积累后成本是否收敛）？
