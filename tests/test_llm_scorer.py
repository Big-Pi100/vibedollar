"""LLM 打分结果解析测试（离线，requests 全部打桩）。

重点：`pipeline/llm_scorer._score_one` 里那段
  去 ```json 围栏 → 正则抽 {...} → json.loads
的容错逻辑，在模型返回「不规整」时必须有**明确**行为（返回 dict 或 None），
绝不能变成"未知"、更不能抛未捕获异常。

同时测试 `pipeline/llm._extract_json` 这个纯函数（含 P0 修复：对象数组）。
"""
from pipeline.config import Config
from pipeline.llm import _extract_json
from pipeline import llm_scorer


class _FakeResp:
    """最小 requests.Response 替身。"""

    def __init__(self, status_code=200, content="", usage=None, text=""):
        self.status_code = status_code
        self._content = content
        self._usage = usage or {}
        self.text = text

    def json(self):
        return {
            "choices": [{"message": {"content": self._content}}],
            "usage": self._usage,
        }


def _cfg(tmp_path) -> Config:
    return Config(deepseek_key="sk-test-not-real", prompt_dir=tmp_path / "prompts")


def _patch_post(monkeypatch, resp):
    """把 requests.post 打桩成固定响应，并让重试不真等。"""
    monkeypatch.setattr(llm_scorer.requests, "post", lambda *a, **k: resp)
    monkeypatch.setattr(llm_scorer.time, "sleep", lambda *a, **k: None)


def _score(monkeypatch, tmp_path, content):
    _patch_post(monkeypatch, _FakeResp(200, content))
    return llm_scorer._score_one(
        {"id": 1, "text": "I really need a cheaper Notion alternative", "comments": ""},
        "notion alternative", _cfg(tmp_path))


# ── _score_one：各种模型输出形态 ─────────────────────────────
def test_plain_json(monkeypatch, tmp_path):
    out = _score(monkeypatch, tmp_path,
                 '{"id": 1, "relevant": true, "is_signal": true, "score": 75, "reason": "wants it"}')
    assert out == {"relevant": True, "is_signal": True, "score": 75, "reason": "wants it"}


def test_fenced_json_block(monkeypatch, tmp_path):
    content = "```json\n{\"id\": 1, \"relevant\": true, \"is_signal\": false, \"score\": 40, \"reason\": \"r\"}\n```"
    out = _score(monkeypatch, tmp_path, content)
    assert out is not None
    assert out["score"] == 40


def test_json_surrounded_by_explanation(monkeypatch, tmp_path):
    content = 'Sure! Here is the result: {"id": 1, "score": 55, "reason": "r"} Hope that helps.'
    out = _score(monkeypatch, tmp_path, content)
    assert out is not None
    assert out["score"] == 55


def test_unparseable_returns_none(monkeypatch, tmp_path):
    out = _score(monkeypatch, tmp_path, "I cannot answer that.")
    assert out is None, "无 JSON 花括号时必须明确返回 None（调用方据此兜底），不能抛异常"


def test_json_without_id_returns_none(monkeypatch, tmp_path):
    out = _score(monkeypatch, tmp_path, '{"score": 90, "reason": "no id field"}')
    assert out is None, "缺 id 键视为无效输出（_score_one 的约定）"


def test_non_dict_json_returns_none(monkeypatch, tmp_path):
    out = _score(monkeypatch, tmp_path, "[1, 2, 3]")
    assert out is None


def test_http_500_returns_none(monkeypatch, tmp_path):
    _patch_post(monkeypatch, _FakeResp(500, ""))
    out = llm_scorer._score_one(
        {"id": 1, "text": "x", "comments": ""}, "p", _cfg(tmp_path))
    assert out is None


def test_http_429_returns_none(monkeypatch, tmp_path):
    _patch_post(monkeypatch, _FakeResp(429, ""))
    out = llm_scorer._score_one(
        {"id": 1, "text": "x", "comments": ""}, "p", _cfg(tmp_path))
    assert out is None


def test_score_coerced_to_int(monkeypatch, tmp_path):
    # 模型偶尔把 score 写成字符串；_score_one 用 int() 归一
    out = _score(monkeypatch, tmp_path,
                 '{"id": 1, "score": "88", "reason": "r"}')
    assert out is not None
    assert out["score"] == 88


# ── batch_score：键保持为入参 id，失败条目被跳过 ──────────────
def test_batch_score_keys_are_int_ids(monkeypatch, tmp_path):
    _patch_post(monkeypatch, _FakeResp(
        200, '{"id": 0, "score": 70, "reason": "r"}'))
    items = [
        {"id": 0, "text": "a"},
        {"id": 1, "text": "b"},
    ]
    res = llm_scorer.batch_score(items, "p", _cfg(tmp_path))
    # 线程池并发，返回键应是入参 id（int），不是字符串
    assert set(res.keys()) <= {0, 1}
    for k in res:
        assert isinstance(k, int)


def test_batch_score_empty_items_returns_empty_dict():
    assert llm_scorer.batch_score([], "p", Config(deepseek_key="x", prompt_dir="/tmp")) == {}


# ── _extract_json：纯函数容错 ───────────────────────────────
def test_extract_json_object():
    assert _extract_json('prefix {"a": 1} suffix') == {"a": 1}


def test_extract_json_array_of_objects():
    # P0 修复：对象数组不能被截成首元素
    assert _extract_json('[{"id": 1}, {"id": 2}]') == [{"id": 1}, {"id": 2}]


def test_extract_json_fenced():
    assert _extract_json('```json\n{"a": 2}\n```') == {"a": 2}


def test_extract_json_garbage_returns_none():
    assert _extract_json("no json here") is None


def test_extract_json_empty_returns_none():
    assert _extract_json("") is None
    assert _extract_json(None) is None
