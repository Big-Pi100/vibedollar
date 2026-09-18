#!/usr/bin/env python3
"""多渠道采集架构 — Provider 抽象层 (v2.9)

设计目标:
1. 多渠道并行 → 服务可靠性 (单通道故障不中断采集)
2. 交叉验证 → 同一帖子/评论从多个来源对比 (数据一致性/质量)

Provider 接口 (所有通道统一实现):
    name: str                      # 通道名 (anysearch/arctic_shift/xpoz/redditapis)
    def search_posts(keyword: str, limit: int) -> list[dict]:
        # 按关键词搜索帖子 (全局搜索能力), 返回帖子 dict 列表
    def search_comments(keyword: str, limit: int) -> list[dict]:
        # 按关键词搜索评论 (评论=线索资产), 返回评论 dict 列表
    def fetch_subreddit_posts(subreddit: str, limit: int) -> list[dict]:
        # 按 subreddit 拉帖子 (无全局搜索能力的通道用这个)
    def fetch_post_comments(post_id: str) -> list[dict]:
        # 按 post_id 拉该帖评论 (评论=线索资产)

帖子 dict 统一格式:
    {source_id, title, body, url, author, platform, score,
     comments_count, comments: [{author, text}]}

v2.9 (2026-09-20) — 缺失通道不再让整条链崩 (既有缺陷修复, owner 已批"修"):
    v2.8 的 get_providers() 在函数体里**无条件** import 四个通道模块 —— 只要有一个
    模块文件缺失, 调用即 ModuleNotFoundError, **其余可用通道一起陪葬**, 调用方只能
    靠 try/except 撞 (scripts/expand_post_store.py 原来就是这么兜的)。
    业务机实测 (2026-09-20): vibedollar_v2/ 树下没有 xpoz_provider.py /
    redditapis_provider.py, 而生产根的 pipeline/ 树下有 —— 同一份 __init__.py 在两棵树
    里行为不同 (取决于 sys.path 先把哪棵树喂给绝对包名 pipeline)。
    现在: 逐个通道做 存在性 (find_spec) → import → 构造 三段保护, 缺哪个跳过哪个,
    warning 日志 + 返回结构 (ProviderRegistry) 里带 skipped/unavailable 明细;
    只要有一个通道活着就返回可用集合, 全缺也返回空集合 —— **永不抛异常**。

为什么不是"删掉死 import"(方案 b):
    docs/architecture-panorama.md 把 anysearch+arctic_shift+xpoz+redditapis 四个一起
    列为 "V3 运行必需（~12 个，绝不可动）"; xpoz/redditapis 是"待 API key", 不是
    "永不启用" (requirements.txt 里钉着 xpoz>=0.7.6)。删掉 = 把"尚未配置"误判成
    "已废弃"。故取方案 a: 逐个装载 + 显式标注可用集合。
"""
import importlib
import importlib.util
import logging
from dataclasses import dataclass, field

log = logging.getLogger(__name__)


@dataclass
class BaseProvider:
    """所有采集通道的基类 (统一接口)"""
    name: str = field(default="base", init=False)  # 子类在 __init__ 设置, 不被构造覆盖
    enabled: bool = True
    hits: int = 0                      # 累计命中数 (统计用)
    errors: int = 0                    # 累计错误数 (健康监控)

    def search_posts(self, keyword: str, limit: int = 10) -> list[dict]:
        raise NotImplementedError

    def search_comments(self, keyword: str, limit: int = 10) -> list[dict]:
        raise NotImplementedError

    def fetch_subreddit_posts(self, subreddit: str, limit: int = 10) -> list[dict]:
        raise NotImplementedError

    def fetch_post_comments(self, post_id: str, limit: int = 50) -> list[dict]:
        raise NotImplementedError

    def _ok(self, results: list) -> list:
        self.hits += len(results)
        return results

    def _fail(self, e: Exception) -> list:
        self.errors += 1
        return []


# 通道清单 (顺序 = 优先级): (name, module, class, 说明)。
#
# ⚠️ module 用**绝对**包路径 pipeline.providers.* —— 这是 v2.8 起的既有语义, 本次
#    修复**刻意不改**: 四个通道里只有 anysearch/arctic_shift 在 vibedollar_v2/ 树下,
#    xpoz/redditapis 只存在于生产根 pipeline/ 树下; 改成相对包名 (from .xpoz_provider)
#    会**静默丢掉两个** docs 列为"V3 运行必需"的通道。绝对路径让两棵树的调用方拿到
#    同一套可用集合 (缺的那两个现在会被显式跳过并标注, 而不是直接炸)。
PROVIDER_SPECS: tuple = (
    ("anysearch", "pipeline.providers.anysearch_provider", "AnySearchProvider",
     "主通道 (全局关键词搜索, 现有限流)"),
    ("arctic_shift", "pipeline.providers.arctic_shift_provider", "ArcticShiftProvider",
     "免费通道 (按 subreddit 深采, 已验证可用)"),
    ("xpoz", "pipeline.providers.xpoz_provider", "XpozProvider",
     "免费通道 (全局搜索, 需 API key 后启用)"),
    ("redditapis", "pipeline.providers.redditapis_provider", "RedditApisProvider",
     "付费兜底 (全局搜索+评论, 需 API key 后启用)"),
)


@dataclass
class ProviderInfo:
    """单个通道的装载结果 —— 返回结构里 skipped/available 明细的来源。

    status: available | missing | import_error | init_error
    """
    name: str
    module: str
    cls: str
    status: str
    detail: str = ""

    @property
    def available(self) -> bool:
        return self.status == "available"

    def as_dict(self) -> dict:
        return {"name": self.name, "module": self.module, "cls": self.cls,
                "status": self.status, "detail": self.detail,
                "available": self.available}


class ProviderRegistry(list):
    """list[BaseProvider] 的子类: 迭代/len/索引/切片照旧 (向后兼容),
    另带"哪些通道没上来、为什么"的明细。

        reg.available            -> ['anysearch', 'arctic_shift']  (可用通道名)
        reg.skipped              -> [{'name','module','reason','detail'}, ...]
        reg.unavailable          -> reg.skipped 的别名 (语义更直白)
        reg.get('arctic_shift')  -> 按通道名取实例, 没有则 default
        reg.status()             -> {'available': [...], 'skipped': [...],
                                     'total': n, 'providers': [...]}
    """

    def __init__(self, providers=(), info=()):
        super().__init__(providers)
        self.info = list(info)

    def names(self) -> list:
        return [getattr(p, "name", "") for p in self]

    def get(self, name, default=None):
        """按通道名 (或类名) 取实例 —— 调用方据此判断可用性, 不必撞异常。"""
        for p in self:
            if getattr(p, "name", "") == name or p.__class__.__name__ == name:
                return p
        return default

    @property
    def available(self) -> list:
        return [i.name for i in self.info if i.available]

    @property
    def skipped(self) -> list:
        return [{"name": i.name, "module": i.module, "reason": i.status,
                 "detail": i.detail} for i in self.info if not i.available]

    unavailable = skipped  # 别名

    def status(self) -> dict:
        return {"available": self.available, "skipped": self.skipped,
                "total": len(self.info),
                "providers": [i.as_dict() for i in self.info]}


def _load_provider(spec: tuple) -> tuple:
    """装载单个通道: 存在性 → import → 构造, 三段保护。

    返回 (实例 | None, ProviderInfo)。**任何**一步失败都只影响本通道 ——
    异常在这里就被吃掉并转成 ProviderInfo.detail, 不抛给调用方。
    """
    name, module, cls_name, desc = spec
    try:
        found = importlib.util.find_spec(module)
    except Exception as e:  # noqa: BLE001 — find_spec 会 import 父包, 父包坏了也走这
        return None, ProviderInfo(name, module, cls_name, "missing",
                                  "模块不可达: %s: %s" % (type(e).__name__, e))
    if found is None:
        return None, ProviderInfo(name, module, cls_name, "missing", "模块文件不存在")
    try:
        mod = importlib.import_module(module)
    except Exception as e:  # noqa: BLE001 — 依赖/SDK 未装、语法错等
        return None, ProviderInfo(name, module, cls_name, "import_error",
                                  "%s: %s" % (type(e).__name__, e))
    klass = getattr(mod, cls_name, None)
    if klass is None:
        return None, ProviderInfo(name, module, cls_name, "import_error",
                                  "模块里没有类 %s" % cls_name)
    try:
        inst = klass()
    except Exception as e:  # noqa: BLE001 — 构造期失败 (缺 key / 依赖等)
        return None, ProviderInfo(name, module, cls_name, "init_error",
                                  "%s: %s" % (type(e).__name__, e))
    return inst, ProviderInfo(name, module, cls_name, "available", desc)


def get_providers(specs=None) -> ProviderRegistry:
    """按优先级返回**可用**的采集通道 —— 缺失的跳过并在返回结构里标注, 绝不抛异常。

    v2.9: 单通道缺失/装载失败只跳过该通道, 其余照常可用。调用方应按**显式返回值**
    判断可用集合 (reg.available / reg.get(name) / reg.skipped), 不要再靠 try/except 兜。

    返回 ProviderRegistry (list 子类) —— for p in get_providers() 的老写法照旧可用。
    specs 仅供测试注入, 生产调用 get_providers() 即可。
    """
    providers: list = []
    info: list = []
    for spec in (PROVIDER_SPECS if specs is None else specs):
        inst, one = _load_provider(spec)
        info.append(one)
        if inst is not None:
            providers.append(inst)
        else:
            log.warning("采集通道不可用, 已跳过: %s (%s) — %s",
                        one.name, one.status, one.detail)
    return ProviderRegistry(providers, info)
