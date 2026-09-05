"""故事 JSON 解析容错测试 — StoryWriter._extract_story_json。

直接运行：python tests/test_story_json_parse.py
也可被 pytest 收集（test_* 函数）。

针对真实冒烟发现的 invalid_story_json 普遍失败：
LLM 输出带 ```json 代码块 / 前后杂散文本 / 尾逗号 / story 被当字符串 / 纯非法。
"""
import shutil
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(ROOT))

from pipeline.config import Config
from pipeline.story_writer import StoryWriter

_tmp_dirs: list = []


def _w() -> StoryWriter:
    tmp = Path(tempfile.mkdtemp(prefix="story_json_"))
    _tmp_dirs.append(tmp)
    return StoryWriter(Config(deepseek_key="test-key", prompt_dir=ROOT / "prompts"))


def test_codeblock_wrapped():
    w = _w()
    raw = ('```json\n{"story": ["Para one content here.", '
           '"Para two content here.", "Para three content here."]}\n```')
    obj = w._extract_story_json(raw)
    assert isinstance(obj.get("story"), list) and len(obj["story"]) == 3, obj
    print("[PASS] ```json 代码块包裹 → 解析成功")


def test_stray_text_before_after():
    w = _w()
    raw = ('Sure! Here is the story for you:\n\n'
           '{"story": ["Para one content.", "Para two content."]}\n\n'
           'Hope this helps!')
    obj = w._extract_story_json(raw)
    assert isinstance(obj.get("story"), list) and len(obj["story"]) == 2, obj
    print("[PASS] 前后杂散文本 → 解析成功")


def test_trailing_comma():
    w = _w()
    raw = '{"story": ["Para one content.", "Para two content.",],}'
    obj = w._extract_story_json(raw)
    assert isinstance(obj.get("story"), list) and len(obj["story"]) == 2, obj
    print("[PASS] 尾逗号 → 容错")


def test_bom_prefix():
    w = _w()
    raw = '\ufeff{"story": ["Para one content.", "Para two content."]}'
    obj = w._extract_story_json(raw)
    assert isinstance(obj.get("story"), list) and len(obj["story"]) == 2, obj
    print("[PASS] BOM 前缀 → 容错")


def test_story_as_string_split():
    w = _w()
    raw = '{"story": "Para one line.\n\nPara two line.\n\nPara three line."}'
    obj = w._extract_story_json(raw)
    assert isinstance(obj.get("story"), list) and len(obj["story"]) == 3, obj
    print("[PASS] story 被当字符串 → 按空行拆分段落")


def test_truncated_tail_recovered():
    w = _w()
    # 截断：最后一个数组元素未闭合 + 尾逗号
    raw = '{"story": ["Para one content.", "Para two content.",]'
    obj = w._extract_story_json(raw)
    assert isinstance(obj.get("story"), list) and len(obj["story"]) == 2, obj
    print("[PASS] 截断 JSON → 恢复出已闭合段落")


def test_pure_invalid_returns_error():
    w = _w()
    obj = w._extract_story_json("this is not json at all, just prose")
    assert "error" in obj
    print("[PASS] 纯非法 JSON → 返回 error（计入重试）")


def _cleanup():
    for d in _tmp_dirs:
        shutil.rmtree(d, ignore_errors=True)
    _tmp_dirs.clear()


def main() -> int:
    tests = [
        func
        for name, func in sorted(globals().items())
        if name.startswith("test_") and callable(func)
    ]
    failed = 0
    for func in tests:
        try:
            func()
        except AssertionError as exc:
            failed += 1
            print(f"[FAIL] {func.__name__}: {exc}")
        except Exception as exc:  # noqa: BLE001 - 测试 runner 兜底
            failed += 1
            print(f"[ERROR] {func.__name__}: {exc!r}")
    _cleanup()
    passed = len(tests) - failed
    print(f"\n{passed}/{len(tests)} tests passed")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
