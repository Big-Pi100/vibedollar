# vibelocal

在本地从 Reddit 公开讨论里，找出**正在等你产品的那些人**。

不跑服务器，不注册账号，不按条计费。数据来自 [ArcticShift](https://arctic-shift.photon-reddit.com)（免费的 Reddit 公开存档），打分用你自己的 LLM key。

## 它做什么

你给一句产品描述，它给你一批帖子：每条带分数、等级、和一句"为什么这条像客户"。

```
$ python -m vibelocal find "a tool that turns messy spreadsheets into clean dashboards"

  · 扩展词 8 个: messy excel data, spreadsheet cleanup, dashboard for non technical…
  · 版块 2 个: r/analytics, r/excel
  · 扫了 2 个版块 + 4 次定向查询，拿到 117 条候选
  · 打分完成 40/40 条
  · 新增入池 7 条（候选 117 → 新 40 → 过阈 7），耗时 72.3s

  [ 58] medium r/analytics  u/Relevant_Ear_8679
        Power BI course in the evenings or just more Excel practice...
        https://www.reddit.com/r/analytics/comments/1y6e6p8/...
        → 作者每周用 Excel 做报表和图表，想改进 pivot tables，属于需求侧实际投入场景...
```

分数是 0-100，等级分三档：

| 等级 | 分数 | 含义 |
|---|---|---|
| `strong` | ≥ 60 | 明确在要你卖的东西 |
| `medium` | 30-59 | 沾边，值得看一眼 |
| `weak` | 20-29 | 弱信号 |

## 快速开始

需要 Python 3.11+ 和一个 LLM key（默认接 DeepSeek，可在 `vibelocal/config.py` 改）。

```powershell
$env:DEEPSEEK_API_KEY = "sk-..."
python -m vibelocal find "你的产品，一句话说清楚"
```

> **必须用 `python -m vibelocal`。** 直接 `python vibelocal/cli.py` 会报 `ModuleNotFoundError: No module named 'vibelocal'` —— 本工具依赖仓库结构、没有打包成可安装的 wheel。

三条最常用的命令：

```powershell
python -m vibelocal find "<产品描述>"   # 加订阅并立刻跑一轮，直接看结果
python -m vibelocal run --all           # 把已订阅的产品都刷一遍
python -m vibelocal leads --min 30      # 看攒下来的线索
```

数据存在 `~/.vibelocal/vibelocal.db`（SQLite）。删掉就是重置。

## 它怎么工作

```
产品描述
  → 英文化（Reddit 是英文社区）
  → 供需分析（你要什么 vs 他们缺什么）
  → 扩展搜索词 + 匹配版块
  → 在 ArcticShift 上按版块扫近期帖子
  → 去掉已经看过的
  → LLM 逐条打分：这个人是不是正在要你卖的东西
  → 入池
```

检索主路径是**按版块整轮扫**，不是逐词搜索。一个版块一次请求拿一批近期帖子，相关性交给打分环节判断。这样一轮在 10 秒量级，而逐词搜索要几分钟。

## 关于 ArcticShift

它是志愿者维护的免费存档，没有鉴权，没有 ToS 陷阱，也没有 SLA。请当成别人的免费服务来用：

- 本工具全局串行限速 220ms，一轮有墙钟上限
- 遇到 429 会**停手**，不是硬撞
- 遇到 422（瞬时限流）退避重试，不当成"没有结果"
- 排序取互动量前 40 条送打分，避免为了多几条线索把人家的接口打满

`query` / `selftext` / `body` 这几个参数在 ArcticShift 上是全表扫描，必超时，所以本工具只用 `title`，且必须带版块锚点。这是它的接口限制，不是本工具的选择。

## 已知限制

- **版块太大取不到**：`r/askreddit` 这类超版会一直 422 超时。工具会跳过并在输出里点名。
- **只看英文**：非英文产品描述会先翻译成英文。
- **只覆盖 Reddit**：Hacker News / 论坛 / 博客不在范围内（可以自己加 provider，接口在 `pipeline/providers/`）。
- **不是实时**：ArcticShift 有小时级索引延迟。
- **会花钱**：打分走你的 LLM key，一轮约几十次调用。

## 仓库结构

| 目录 | 作用 |
|---|---|
| `vibelocal/` | 本工具：CLI、存储、检索、主流程 |
| `pipeline/` | 引擎基础层：LLM 调用、扩词、供需分析、provider |
| `prompts/` | 扩词与打分的提示词 |

## License

MIT
