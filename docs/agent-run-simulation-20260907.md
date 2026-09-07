# Agent 运行模拟：客户用例推演（355 = vibedollar 自订阅 dogfood）

> 目的：演示"感知→思考→行动→验证"agent 在真实数据上的运行轨迹——不是空想流程，
> 观察输入全部取自 355 生产库 2026-09-07 19:50 真实快照；plan/action/verify 为
> 按设计决策表（frontend-agent-refactor-design §5.2）的推演（标注 `[模拟]`）。
> 客户视角：vibedollar 用户买了订阅，agent 替他无人值守跑"找客户"。

---

## 0. 起点：355 真实快照（2026-09-07 19:50）

```
库存:  new 93 / sent 0 / delivered 34 / rejected 119     ← stock=93 (new+sent)
词表:  13 active 全有命中 (entity 5: first customers hit38 / early adopters 29
       / beta users 31 / product launch 35 / pre-launch 20;
       competitor 3: gummysearch 7 / alt 9 / f5bot 15;
       tail 5: find customers 14 / beta testers 12 / first users 7 / people asking 11 /
       high intent 18)                                    ← 无 0 命中词 (F3 已清)
今日入池 246 (M1 全类型取词后对存量扫出的爆发)
post_store 今日 22483 帖 (collecting_ok=true)
近 30 天扩词记录: 全是 zero_hit 退役 (今天 F3 清 8 词), 无主动扩词
sub 命中面: SaaS 58 / startups 26 / buildinpublic 20 / SideProject 18 / webdev 14 ...
```

**agent 首轮观察**：stock=93>0（可交付量足）、今日入池 246（远超任何日线）、
词表 13 词全命中、采集正常 → **判据①②③ 全绿 → 首轮 = wait（快环消化），0 次 LLM**。

---

## 1. 轮次推演（多日时间线）

### D1 19:55 — 首轮：wait（快环消化）

**感知（真实）**：如上快照。
**思考 [模拟]**：
```
观察:  stock=93 new (待评分堆积) | 词表 13/13 命中 | today pooled 246 | collecting ok
判据① stock>0 → 评分压力高 → 快环消化 (机械, 不进思考层)
判据② 词面边际产出: NEW30 = 无扩词记录 (F3 清理非扩词) → 无扩词信号
判据③ 采集 ok, sub 命中面广 → 无供给问题
决策: wait — 先让快环把 93 条 new 评完 (引擎自动领→评→提交)
reason: "存量堆积 93 条未评, 词面健康无扩词需求 — 评分是当前瓶颈非词表"
```
**行动**：无（快环自动跑：claim 20/批 → 引擎评分 → submit；~5 批评完 93）
**验证**：评完 → new→delivered/rejected 分流；看 delivered 命中率（多少被判相关）
**日志 [模拟]**：`round D1: wait | stock 93 → 评完 new≈0, delivered+~25 rejected+~68`

---

### D2 10:00 — 词面边际产出进入视野

**感知（真实演化推演 [模拟]）**：
```
库存:  new 12 (D1 评完后又入少量) | delivered 59 | rejected 187
今日入池: 30 (存量爆发已过, 回到增量流 — 验证了承诺线失真: 首日 246 → 次日 ~30)
词表:  13 active, hit 基本不再涨 (存量已扫净 — 90 天库里该词的帖都进池了)
NEW30 判据②: 最近扩词 = 无 (上一轮扩词是很久前 kwInit) → 词面 30 天未扩
sub 命中面: SaaS 仍居首, 但今日新增帖里新 sub 少
```
**思考 [模拟]**：
```
判据① stock=12 低 (快环快评完)
判据② NEW30 命中率 = N/A (30 天无扩词) 且 现有词 hit 停滞 (存量扫净) →
         词面可能饱和 — 但直接扩词前应 probe 验证"还有哪些表达能带来新命中"
判据③ collecting ok (今日 30 条增量来自池内 sub 新帖)
决策: search_probe — 用 sd 里的需求表达 (如 "getting first users" / "no customers yet"
      "how to get beta testers") × SaaS/startups/indiehackers 探测池外是否还有货
```
**行动 [模拟]**：
```
vibe_search_probe(sid=355, query="how to get first users",
                  subreddits=["SaaS","startups","indiehackers","Entrepreneur"], limit=5)
→ ArcticShift 返回: SaaS 5 帖 (2 新入 store) / startups 3 (1 新) / indiehackers 4 (3 新)
   / Entrepreneur 2 (0 新) — 池外确有未覆盖的帖
```
**验证**：probe 命中 → 该词值得扩（有货）→ 下一步 expand_keywords
**日志 [模拟]**：`round D2: search_probe "how to get first users" → SaaS5/startups3/IH4/Ent2, 6 新帖入库 → probe 有效`

---

### D2 10:05 — 扩词（probe 验证后, 非 blind）

**感知**：probe 结果（上一步 verify）。
**思考 [模拟]**：
```
判据②: probe 证明 "how to get first users" 类表达池外有货 → 词面未饱和 → 扩词有效
决策: expand_keywords — add ≤5 个 probe 验证过的需求侧词
      (first users / no paying customers / how to get beta testers / getting traction)
reason: "probe 显示池外 SaaS 社区在用这些表达但词表没覆盖 — 扩词补召回面"
```
**行动 [模拟]**：
```
vibe_keyword_add_batch(sid=355, source=auto, keywords=[
  {kw:"getting first users", kw_type:"tail"},
  {kw:"no paying customers yet", kw_type:"tail"},
  {kw:"how to get beta testers", kw_type:"tail"}])
→ 返回 added=3 (进 word_queue + fresh_kw 触发即时匹配)
```
**验证**：fresh_kw 立即跑一轮 → 新词 FTS 命中率（>0 则扩对了）
**日志 [模拟]**：`round D2: expand +3 tail (probe-validated) → fresh_kw: 2/3 新词命中 (getting first users hit4 / how to get beta testers hit6)`

---

### D5 — 扩词后验证：命中率 vs 产出

**感知 [模拟]**：
```
NEW30 判据②: D2 扩的 3 词 — "getting first users" hit5 pooled5 (delivered 2)
              "how to get beta testers" hit6 pooled6 (delivered 1)
              "no paying customers yet" hit0 (F3 退役边缘) — probe 说 SaaS 有货
              但词形状可能偏展示帖 (no customers = 很多人说, 但多是 show-off 帖)
今日入池: 28-35/天 稳定
```
**思考 [模拟]**：
```
判据②: 2/3 新词有产出 (有效) ; 1 词 0 命中 (F3 将自动退 — 让 F3 处理, 不手动停)
       词面边际产出 = 新词命中率 ~67% → 仍可继续探 (但频率降 — 等这批词产出稳定)
决策: wait + 观察 — 刚扩的词还在验证窗, 让 pipeline 多跑几轮看 delivered 质量
      (F3 自动退 0 命中词, 无需 agent 干预 — 验证门控: 结果未明前不重复扩)
```
**验证**：看新词 delivered 质量（是否真相关）
**日志 [模拟]**：`round D5: wait (验证窗) | 扩词 2/3 命中, F3 将退 no paying customers`

---

### D10 — 词面扫净信号 → 策略切换（widen_pool）

**感知 [模拟]**：
```
NEW30 判据②: 近 10 天扩 6 词 → 3 命中 (50%) → 后 3 词命中率骤降 (F3 退 2)
             → 词面边际产出下降: 该产品需求表达在池内 sub 已基本覆盖
sub 命中面: 一直 SaaS/startups/IH/SideProject — 无新 sub 出现
今日入池: 降到 12/天 (池内 sub 新帖自然速率)
```
**思考 [模拟]**：
```
判据②: NEW30 命中率 50%→下降 → 词面接近扫净 (现有表达都试过)
判据③: collecting ok 但今日增量降 → 不是采集停, 是"池内 sub 的需求帖速率"
       已到自然水平 — 扩更多词对增量提升有限
决策: widen_pool — 注册表 (27,591, 已月度刷新) 里重跑词法匹配
      (产品描述实义词 → catalog_search) → 看有没有漏掉的 niche sub 值得拉
reason: "词面边际产出降 (F3 连退 2) + 池内 sub 增量到自然速率 → 转向扩 sub 面
        (名录内检索, 不突破 — §7.3)"
```
**行动 [模拟]**：
```
vibe_widen_pool(sid=355, n=10)
→ catalog_search("find customers reddit saas startup") 命中 12 个候选
   → 其中 3 个不在池: r/juststart / r/indiebiz / r/sidehustle → ensure_sub + 7 天首拉
```
**验证**：新 sub 拉入后 → 下几轮 pipeline 看这些 sub 是否产出相关帖
**日志 [模拟]**：`round D10: widen_pool → 3 新 sub (juststart/indiebiz/sidehustle) 入池首拉 → 观察产出`

---

### D15 — 稳态：验证门控 + 物理限流感知

**感知 [模拟]**：
```
库存: new 稳定 5-15 | delivered 累计 ~140 | rejected ~450
今日入池: 18 (扩 sub 后略升)
sub: juststart 产生 3 条相关 (扩对了) / sidehustle 0 相关 (可能持续观察或 F3 sub 通道退)
词面: 稳定, 偶发扩词 (probe 验证后)
```
**思考 [模拟]**：
```
判据②③: 词面 + sub 面都稳定 → wait / 偶发 probe
物理限流: vibe_supply_status 显示 arctic.limited=true (词搜/probe 撞 429)
决策: wait — 限流中不发起供给动作 (probe/expand/widen 全暂停), 恢复后继续
      (物理等待, 非冷却 — §5.3)
```
**日志 [模拟]**：`round D15: wait (arctic limited) | 稳态: 词面 13+6-2=17 active, 日入池 ~18, 月交付进度正常`

---

## 2. 模拟揭示的设计验证点

| 设计点 | 模拟证据 |
|---|---|
| **承诺线不做每日门槛** | D1 首日 246 vs D2 次日 30 — 若用"pooled_today<line"判 gap, D2 起永远扩词死循环；模拟中 agent 靠 NEW30 边际产出判断, D2 才因"30 天未扩"才动作 |
| **扩词前先 probe**（非 blind） | D2 先 search_probe 验证"first users 表达有货"再扩 — 避免扩了等 30min 发现 0 命中 |
| **验证门控替代冷却** | D5 扩词后 wait 等结果（非等 30min 时钟）；F3 自动退 0 命中词, agent 不手动干预 |
| **策略切换**（不暂停） | D10 词面扫净 → 不停摆, 切换 widen_pool 扩 sub 面（名录内） |
| **物理限流透明** | D15 supply_status.arctic.limited → agent 暂停供给动作, 恢复继续 |
| **0 命中词自动清退**（F3） | D5 "no paying customers yet" 0 命中 → F3 自动退役（已实现, agent 无需管） |
| **成本纪律** | 全程 13 轮仅 ~6 次 LLM 决策（多数轮 wait 0 LLM）+ 3 次 probe + 1 次 widen — 非每轮都问 |

---

## 3. 每轮审计日志形态（§5.4 — 完整 context 留痕）

以 D2 10:00 probe 轮为例（实际 agent-logger 会存 world_raw 全量）：
```json
{
  "round": {"ts": "2026-09-08T10:00:00", "sid": 355, "round_no": 7},
  "world_raw": {"inventory": {"new": 12, "sent": 0, "delivered": 59, "rejected": 187},
    "keywords": [{"kw": "first customers", "query_count": 12, "hit_count": 38, ...}],
    "today_pooled": 30, "collecting_ok": true, "catalog_last_updated": "2026-09-01"},
  "context_prompt": {"sys": "You are the vibedollar demand-discovery agent...", 
    "user": "[TOP] first customers q12 hit38...\n[SICK] ...\n[NEW30] (none in 30d)..."},
  "llm_raw": "{\"action\":\"search_probe\",\"target\":{\"query\":\"how to get first users\",...}}",
  "plan": {"action": "search_probe", "target": {...}, "expect": "probe 命中>0 则扩词"},
  "action": {"tool": "vibe_search_probe", "args": {...}},
  "action_result": {"SaaS": {"found": 5, "new_into_store": 2}, ...},
  "verify": {"probe_hit": true, "next": "expand_keywords"},
  "cost": {"tokens_in": 920, "tokens_out": 180, "ms": 3400, "est_usd": 0.004}
}
```
**分析用途**：回放可看到 — 为何 D2 判 probe（world_raw 显示 NEW30 空 + hit 停滞）；
llm_raw 是否遵循输出契约；probe 结果如何驱动下一步。调 prompt 时可对比同信号下不同轮 plan。

---

## 4. 客户价值总结（这个用例证明了什么）

1. **无人值守自动找客户**：355 从 D1 存量消化 → D2 probe+扩词 → D10 widen sub →
   词表/sub 面随真实反馈演化，不需要用户点"立即优化"。
2. **不浪费**：LLM 决策只在有信号时发生（healthy 轮 0 调用）；扩词先 probe 验证；
   0 命中词 F3 自动退。
3. **可审计可调优**：每轮完整 context 留痕 — 用户/开发者能回放"agent 为什么这么干"。
4. **供给边界正确**：扩词（词面）→ probe（验证）→ widen（名录内扩 sub）→ 都在
   设计边界内（不突破名录、不绕过限流、不直连 ArcticShift）。
