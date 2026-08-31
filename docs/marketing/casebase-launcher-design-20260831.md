# 案例库→订阅启动器方案（管线冷启动根因修复）— 2026-08-31

> 用户指正（2026-08-31 22:12）：整个管线根本没启动——案例库 486 案例但
> "案例库→订阅"自动入口不存在（A1 选材源 = 已有订阅的候选——鸡生蛋）。
> 本方案补齐管线自动启动器。

## 一、根因（实证）

```
设计定调: A1 选材输出 → subscriptions 登记 → B4 订阅（"选材→订阅前置"）
实际:     A1 选材源 = 已有订阅的候选（vibe_leads）——无候选 → A1 不产
          登记 → B4 空转 → 无新订阅 → 候选枯竭 —— 鸡生蛋死锁
历史:     b_line 9 条订阅 = 08-22/23 手动从案例库建的（人工启动——断供后
          管线停摆）—— cold/hot 轨道的自动启动从未存在
证据:     active 订阅 cold 2（手动 294/295）+ hot 0 + comp 8（历史）——
          自动系统产出订阅数 = 0
```

## 二、方案：casebase_launcher.py（管线自动启动器）

```
vibe_knowledge 案例库（486 案例）
  ① 过滤: 已订阅（product_subs 存在）/ 竞品（is_competitor / 规则命中）
  ② 挑选（2026-08-31 review 补——敲门砖前提）:
     优先"官网确认 ✓ + 邮箱可得"的案例（knowledge 案例含 founder/
     url/email 字段时优先）——冷门轨敲门砖的前提（A1 草稿卡邮箱探测——
     订阅了邮箱探测不到的案例 = 无效订阅——候选白积累）
     无邮箱信息的案例排在候选队列尾部（可后续人工补邮箱再激活）
  ③ 组装: name+tagline+description → 组装 ≥20 词描述
  ④ 登记: subscriptions（status=采集中——模拟 A1 输出）
  ⑤ 触发: 调 sub_operator --subscribe（真实 B4 自动订阅链——
           竞品检查 → 负载分配 → vibe_subscribe → 回写）
  ⑥ 节奏: 每次跑选 N 条（默认 3——防订阅池膨胀/额度上限）
          N 由 creation_params b4_launch_batch 控制（版本化）
```

**轨道分流**：默认 cold（敲门砖）。**首批全 cold**（hot key mkt_09/10 未启用）。
**hot 分流判定启用时重定义（2026-08-31 review）**：原"category 命中教育/工具类 → hot"
不成立——hot 轨是"需求文内容源"（Reddit 需求讨论多的产品）——应基于
**需求信号适用性**（如候选池历史需求帖密度）而非产品类型——启用时另定。

**幂等**：案例 slug 去重（已订阅/已登记跳过——重跑安全）。

**触发**：每日 06:10（C1 06:00 后——先用 A1 消耗已有候选，再补新订阅）；或手动 `--run --n=3`。

## 三、配套：sent 229 残留清理

**sent 229 = cancelled 订阅领取未评分残留**（08-18~29）——退订后无人评分——永久堆积。

处理（3 选项）：
- **A（推荐）归档**：cancelled 订阅的 sent 残留标记 expired（服务端有 expired 状态——108 条已是）——干净归档——巡检 sent_stuck 归零
- B 补评：对 cancelled 订阅的 sent 跑 mkt_scoring（可能产出 delivered——但订阅已取消——交付给谁？无意义）
- C 保留观察：不动（但 sent_stuck 告警持续）

## 四、实施清单

1. `casebase_launcher.py`（过滤→挑选→登记→触发 sub_operator）
2. sent 229 归档（cancelled sent → expired——SQL 迁移）
3. 轨道分流参数（creation_params b4_launch_batch）
4. cron 每日 06:10 挂载 + 控制台"订阅来源"标注
5. 巡检联动（已有：casebase_n/hot 空/sent_stuck 检查——本轮已加 ✓）

## 五、验收

- 案例库 486 → 自动建 N 个订阅（cold/hot 轨道出现自动产出）
- 下一轮 pipeline 自动积累候选 → A1 判真 → 草稿（管线首次全自动启动）
- 巡检"全链节点"显示 cold/hot >0 + sent_stuck 归零

## 待确认

1. 每次启动器选 N 条（默认 3？）
2. 轨道分流：首批全 cold 还是按类型分流 hot？（hot key mkt_09/10 是否要先用？）
3. sent 229 归档（选项 A 推荐）还是补评？
