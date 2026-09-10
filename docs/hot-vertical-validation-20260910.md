# 热垂直验证（SaaS/创始人）— #371 实测 (2026-09-10)

> 目的: 验证"热垂直可满足 pro 承诺线（交付 100/天）"的假设, 与 dog 窄垂直(#367 ≈59/天)
> 形成对照。owner 指示顺序: ①官方样本 ②热垂直验证 ③再落地交付评估。
> 关联: docs/comment-channel-rootcause-fix-20260910.md ·
> docs/delivery-assessment-367-worked-example-20260910.md。

## 1. 实验配置

| 项 | 值 |
|---|---|
| 订阅 | **#371** (新建; 与已 cancelled 的 #138 同赛道) |
| 产品 | reddit lead generation tool for indie hackers and saas founders |
| 面 | 12 个已验证 SaaS sub: SaaS · startups · Entrepreneur · indiehackers · microsaas · EntrepreneurRideAlong · roastmystartup · SideProject · buildinpublic · smallbusiness · sweatystartup · webdev |
| 词 | post 10 (tail) / comment 14 —— 均在匹配上限内 (帖 30 / 评 15) |
| 语料 | **≈74,600 帖 + 6,180 评论** (SaaS 面) = dog 面 (2,969 帖 + 4,870 评论) 的 **~25×** |
| 参照 | 历史同类订阅 #138: delivered 149 / rejected 474 → 相关率 23.9% |

## 2. 候选波（7d 语料窗）

**8,695 条候选**（≈ **1,242/天** = dog 173/天的 **7.2×**）

| kw_type | 贡献 | 主要词 |
|---|---|---|
| tail (帖) | **7,475** | first customers 2310 · landing page 1070 · finding users 1041 · saas marketing 755 · validate my idea 660 · product hunt 532 · cold email 431 · beta testers 388 · indie hackers 173 · customer acquisition 115 |
| comment (评) | **1,220** | my product 417 · how do i find 357 · my saas 110 · market research 88 · validate my 86 · getting users 49 · paying customers 41 · paying users 31 · build in public 14 · saas founders 13 · product hunt launch 12 · indie founder 2 |

per sub: SaaS 2681 · buildinpublic 1506 · SideProject 1438 · smallbusiness 956 · indiehackers 585 · startups 488 · webdev 340 · microsaas 257 · Entrepreneur 247 · EntrepreneurRideAlong 98 · roastmystartup 97 · sweatystartup 2

## 3. 相关率（两组独立抽样）

| 抽样 | 样本 | 相关 | 率 | 说明 |
|---|---|---|---|---|
| 官方评分（3 批 × 10，claim 顺序） | 30 | 6 | 20% | 集中在 buildinpublic（自述/展示类），第 1 批 50% / 第 2 批 10% / 第 3 批 0% |
| **按 sub 分层随机**（8 sub × 6） | 48 | 7 | **15%** | 主口径（代表性更好） |
| 合计 | 78 | 13 | ~17% | — |

分层明细（相关/6）：**SaaS 3** · **microsaas 2** · smallbusiness 1 · startups 1 · buildinpublic 0 · indiehackers 0 · SideProject 0 · webdev 0

**强相关样例**（真实交付内容）:
- 「I know nothing about customer acquisition… how am I supposed to get beta or real users? LinkedIn cold outreach is hard」(90)
- 「everyone says cold outreach for first 10 customers but I find it hard… Instagram DMs nobody opens」(85)
- 「I analyzed 100 SaaS founder stories to understand how indie founders actually get customers on Reddit」(80)
- 「I want to find people willing to pay for my idea before building anything」(70)
- 「founder asking which Reddit communities to learn growth from」(70)

**噪声源**: 自述/里程碑/营收故事、产品展示、教程与经验分享、平台广告（PH/PeerPush）、`[removed]` 正文、服务商自荐。

## 4. 对照与结论

| 垂直 | 候选/天 | 相关率 | 相关/天 | vs pro 100/天 | 评估状态 |
|---|---|---|---|---|---|
| dog (窄, #367) | 173 | 34% | **≈59** | 59% | `shortfall`（供给侧封顶） |
| **SaaS/创始人 (热, #371)** | **1,242** | 17% | **≈211-248** | **2.1-2.5×** | `committed_ok`（供给充裕） |

**结论**: ① 假设成立 —— **热垂直供给远超承诺线**；② 承诺可行性由**垂直语料总量**决定，
不由词表或算法决定（dog 的两侧杠杆都已封顶，SaaS 面语料是 dog 的 25×）；
③ 热垂直下**瓶颈转移到客户侧配额**（quota 3000/月 = 100/天，恰好等于目标日线）,
即"供给够，客户能不能评得完"成为新约束。

## 5. 口径与遗留

1. 1,242/天 为 7d 语料窗折算的稳态估计; 需 1-2 个自然日实测确认。
2. 相关率两组抽样给出 15-20%, 取 ~17%; 样本 78 条（其中 30 条为官方提交）。
3. **run_log 缺口（小 bug）**: #371 的大波（8,695）**未出现在 run_log**
   （订阅创建时立即触发的 `_v3_immediate` 运行只 print 不写 run_log）→ 18:37 轮日志显示
   `pooled=0` 而实际池内有 8,695 条。建议补日志（避免误判"没匹配到"）。
4. 池内 8,685 条待评分 candidate; 配额已用 75/3000; 全部产品配额为账号级共享。
5. #371 的 12 个面中 11 个已在池（`roastmystartup` 当轮排队取货）。
