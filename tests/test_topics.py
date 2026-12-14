"""AI 議題分類的單元測試（AI 換成假的函式，不會真的呼叫）。"""
import json

import pandas as pd
import pytest

from core import yt_topics as tp


def _videos(n=10):
    return pd.DataFrame({"video": [f"v{i}" for i in range(n)],
                         "title": [f"新聞{i} {'颱風' if i % 2 else '選舉'}" for i in range(n)],
                         "views": [100 * (n - i) for i in range(n)]})


def fake_ai(text, question):
    if "JSON 陣列" in question:
        return '```json\n["選舉", "颱風"]\n```'
    rows = [line.split("|") for line in text.splitlines() if "|" in line]
    return json.dumps({r[0]: ("颱風" if "颱風" in r[1] else "選舉") for r in rows}, ensure_ascii=False)


def test_parse_json_tolerates_extra_text():
    assert tp._parse_json('好的，結果如下：{"0": "A"} 以上') == {"0": "A"}
    assert tp._parse_json("沒有 JSON") == {}
    assert tp._parse_json("{壞掉的 json}") == {}


def test_classify_videos_uses_cache():
    calls = []

    def ai(text, q):
        calls.append(q)
        return fake_ai(text, q)

    v, cache = _videos(), {}
    s = tp.classify_videos(v, ["選舉", "颱風"], cache, llm=ai)
    assert s.tolist() == ["選舉", "颱風"] * 5
    tp.classify_videos(v, ["選舉", "颱風"], cache, llm=ai)   # 第二次全部走快取
    assert len(calls) == 1


def test_classify_videos_unknown_topic_becomes_other():
    s = tp.classify_videos(_videos(2), ["選舉"], {}, llm=lambda t, q: '{"0": "外星人", "1": "選舉"}')
    assert s.tolist() == ["其他", "選舉"]


def test_classify_videos_bad_ai_raises():
    with pytest.raises(RuntimeError):
        tp.classify_videos(_videos(2), ["選舉"], {}, llm=lambda t, q: "我不知道")


def test_auto_classify_and_summary():
    v = _videos()
    series, topics = tp.auto_classify(v, fake_ai, {}, metric="views")
    assert topics[:2] == ["選舉", "颱風"]
    summary = tp.summarize_topics(v.assign(topic=series), main="views")
    assert set(summary.iloc[:, 0]) >= {"選舉", "颱風"}
    assert "選舉" in tp.topic_top_videos_text(v.assign(topic=series), 2, "views")
