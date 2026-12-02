# vibelocal

在本地从 Reddit 公开讨论里，找出正在等你产品的那些人。

数据来自 [ArcticShift](https://arctic-shift.photon-reddit.com)（免费的 Reddit 公开存档），相关性打分用你自己的 LLM key。

## 快速开始

需要 Python 3.11+，以及一个 LLM key（默认接 DeepSeek）。

```powershell
$env:DEEPSEEK_API_KEY = "sk-..."
python -m vibelocal find "你的产品，一句话说清楚"
```

> **必须用 `python -m vibelocal`。** 直接 `python vibelocal/cli.py` 会报 `ModuleNotFoundError: No module named 'vibelocal'` —— 本工具依赖仓库结构、没有打包成可安装的 wheel。

**所有命令都要在仓库根目录执行**（就是有 `vibelocal/` 和 `pipeline/` 的这一层），不是 `cd vibelocal` 之后执行。

## 费用

- 软件本身**免费**，MIT 许可（见 [LICENSE](LICENSE)）
- 花的是**你自己的 LLM token 钱**，按你选的模型和用量算
- ArcticShift 是免费的公开存档，不收钱

## 命令

| 命令 | 作用 |
|---|---|
| `python -m vibelocal find "<产品描述>"` | 加订阅并立刻跑一轮，直接看结果 |
| `python -m vibelocal add "<产品描述>"` | 只加订阅，不马上跑 |
| `python -m vibelocal run --all` | 把已订阅的产品都跑一遍 |
| `python -m vibelocal leads --min 30` | 看已经攒下来的线索 |
| `python -m vibelocal subs` | 列出订阅 |

详细用法（输出字段、分级阈值、已知限制、仓库结构）见 [vibelocal/README.md](vibelocal/README.md)。
