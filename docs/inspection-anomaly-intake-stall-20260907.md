# 巡检异常调查报告：摄入停滞 + pull_sub 心跳超时（2026-09-07）

> 触发：巡检报告 10:05/10:39/12:05 连续报 🔴 sub_pull 心跳超时（503min）+ 🟡 内容摄入停滞。
> ~~结论先行：两处异常均为巡检口径误报——系统实际健康~~ →
> **【Review 修正 12:33-13:0x】**：摄入停滞为**真实故障**（sub_pull_state.last_post_ids
> 脏数据崩 tick 循环——非口径误报、非 ArcticShift 故障），已修复并验证（pulled 40/0 errors）。

---

## 1. 巡检异常（原始）

| 时间 | 异常 |
|---|---|
| 10:05 | 🔴 sub_pull 心跳超时 383min；🟡 内容摄入停滞（post_store 4-6k/h → ~20/h）|
| 10:39 | 🟡 摄入停滞 ~6h（ArcticShift HTTP 422 ×9/6h——疑似北极源拉取失败）|
| 12:05 | 🔴 sub_pull 心跳超时 503min（03:42 起无 pull_sub）|

## 2. 调查证据链

### 2.1 服务/调度状态（run_log 实证）

```
✅ pull 总心跳【正常】: 每 ~90s 在跑（12:13/12:14/12:16/12:17）
   detail: pulled=0 paused=0 retired=0 prioritized=16
✅ 熔断 closed（circuit_state('arctic_shift') = closed/skip=False——无停拉）
✅ v3-backend 11:46 重启正常（"pull 60s / pipeline 30min" 启动日志干净）
⚠️ 但 pulled=0 持续 9h（03:42-12:3x）——【真实异常信号，非正常态】
```

### 2.2 ~~pull_sub "503min 超时" = 巡检口径误报~~ → **真实故障：tick 循环崩**

```
初判（误）: pull_sub 只在有到期 sub 时写 → 24h 周期内无到期 → 无明细（正常）
Review 修正: 手动查询实证【1232 个 sub 到期】(1173 个 1h 周期 + 多个 last_pull 空)
  + 手动跑 tick_once = pulled=0 errors=40（40 个到期 sub 全失败）
  → 不是"无到期"，是"到期了但拉取循环崩"（pull_sub 明细从不写 = 真停滞）
```

### 2.3 ~~摄入停滞 = 口径误报（补历史完成）~~ → **真实故障：脏数据崩 json 解析**

```
【根因】(Review 深挖 12:33-13:0x):
  sub_pull_state.last_post_ids 脏数据 = "'{}'"（带外层单引号——历史写入 bug）
  → tick 循环 json.loads(last_ids_json) 抛 "Expecting value: line 1 column 1"
  → 每个【拉取成功的 sub】都在更新间隔前崩 → 全部进 errors → pulled=0
  → 摄入停滞 9h（ArcticShift 拉取本身正常——fetch 直连 200 有数据实证）
错误把 ArcticShift 422 当主嫌疑——实际是自身脏数据 + 无防护 json.loads

【修复】(commit 7f83414 + 前置链 fa6c5e9→eb12a44→0b89fa1→4f2f3ec→9ad9754):
  - _safe_loads(): last_post_ids 脏数据当空列表（tick 不中断）
  - 存量清洗: "'{}'" → '[]'（clean_lpids 脚本）
  - 验证: tick_once pulled=40 errors=0 ✓（摄入恢复）
```

### 2.4 ArcticShift 422 = 真实但低影响（取证中）

```
422 每 20-90min 1 次（16 个到期 sub 拉取里偶尔 1 个——大部分成功 fetched=0）
手动验证（服务器 IP）:
  ✅ 单发 200 / 20 连发（间隔 1s）200 / after=epoch 全窗口（1h-90d）200
  ✅ limit=100 200 / headers（含 referer/meta-app）一致
  ⚠️ 未复现 422——差异只剩具体 subreddit 名 + after 水位值
取证改动（8ad30ed——已部署）: 422 日志带完整 URL（瞬时分支 + 最终分支
  url[:80]→[:200]）——下次 422 即抓到确切请求
```

## 3. 结论（Review 修正版）

| 项 | 判定（修正） | 处置 |
|---|---|---|
| pull_sub 心跳 503min | **真实故障**（tick 循环崩——非"24h 周期无到期"）| 已修（_safe_loads + 清洗）——验证 pulled 40/0 |
| 内容摄入停滞 | **真实故障**（脏数据崩 json.loads——非"补历史完成"）| 已修（同上）——验证摄入恢复 |
| ArcticShift 422 偶发 | 真实低影响（大部分拉取成功）| 取证日志已部署——下次 422 抓 URL 定位 |
| 系统健康（修复后）| ✅（服务/心跳/摄入/熔断全正常——pulled 恢复）| — |

## 4. 遗留待办

- [ ] 422 取证：等下次 422（20-90min 窗口）→ journalctl 抓带 URL 日志 → 定位
- [x] ~~巡检口径修正~~ —— **已完成（2026-09-08 巡检改进）**：巡检 pull_sub 阈值
      防"误报掩盖真故障"—— 旧判据 pull_sub age>15min→🔴 在"无到期 sub/24h
      周期"时合法静默数小时必误报（10:05 即此形态误标口径误报）；而真停滞
      （到期 sub 全失败 pulled=0）时 pull_sub 同样静默 → 需到期数区分。
      修正判据（ops_check + inspect 双改，已部署验证）：
      ① pull（每 ~60s 无条件写）→ 调度主心跳：停 >15min → 🔴 v3-backend 宕/卡死
      ② pull_sub 停滞 = 有到期 active sub（hb.pull_sub.due_n>0，口径对齐
         tick_once: sub_monitor active + last_pull_at 空/到期）且无明细 >40min → 🔴
      ③ due_n=0（无到期）→ 静默合法不告警；due_n 缺失/旧 ops_check → 🟡 升级提示
      验证：单测 6 场景（合法静默/真停滞/正常到期/主心跳停摆/正常/旧版降级）全过；
      实跑巡检 due=1232 正消化中 age 11s → 不误报 🔴；反向因 due_n>0 若无明细
      40min 即 🔴（09-07 dirty last_post_ids 实证形态可捕获）
- [ ] 取证改动（8ad30ed）已提交本地+部署——422 抓到根因后连同修复一并收尾

---
调查只读为主（一处取证日志改动已批准部署）；Review 修正含一处根因修复（脏数据）
已部署验证（7f83414）。
