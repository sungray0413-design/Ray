"""YouTube 後台數據整理的單元測試（不連網路）。"""
import pandas as pd

from core import youtube_analytics as ya


def test_merge_video_frames_sums_and_weights():
    a = pd.DataFrame({"video": ["x", "y"], "views": [100, 50], "averageViewPercentage": [40.0, 10.0]})
    b = pd.DataFrame({"video": ["x"], "views": [300], "averageViewPercentage": [60.0]})
    g = ya._merge_video_frames([a, b, None, pd.DataFrame()], "views,averageViewPercentage", "-views")
    x = g.set_index("video").loc["x"]
    assert x["views"] == 400
    assert abs(x["averageViewPercentage"] - 55.0) < 1e-9   # 用觀看次數加權：(40*100+60*300)/400
    assert g["video"].tolist() == ["x", "y"]


def test_merge_video_frames_empty():
    assert ya._merge_video_frames([], "views", "-views").empty


def test_channel_breakdown():
    df = pd.DataFrame({"video": list("abc"), "channelTitle": ["A", "A", ""], "views": [10, 30, 60]})
    cb = ya.channel_breakdown(df, "views")
    assert cb["channelTitle"].tolist() == ["(未知)", "A"]
    assert cb["影片數"].tolist() == [1, 2]
    assert cb.iloc[:, -1].tolist() == [60.0, 40.0]


def test_localize():
    out = ya.localize(pd.DataFrame(columns=["title", "views", "未知欄位"]))
    assert "標題" in out.columns and "未知欄位" in out.columns


def test_match_channel():
    chs = [{"title": "中天新聞"}, {"title": "中天新聞 精華"}, {"title": "大新聞大爆卦"}]
    assert ya._match_channel(chs, "中天新聞")["title"] == "中天新聞"   # 完全相同優先
    assert ya._match_channel(chs, "爆卦")["title"] == "大新聞大爆卦"   # 唯一的部分符合
    assert ya._match_channel(chs, "新聞") is None                      # 部分符合但不唯一
