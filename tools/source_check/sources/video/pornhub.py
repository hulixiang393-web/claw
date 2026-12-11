"""pornhub（PornHub）· 视频源检测登记。

自动生成于 2026-11-13 的内容层复核；实测基线：
    直链 206 mp4

改这个源就改这个文件；约定见 tools/source_check/README.md。
"""

SOURCE = {
    "id": "pornhub",
    "type": "video",
    "expect": {"chapters": 2, "samples": 3},
    "baseline": "直链 206 mp4",
    "quirks": (
        "HLS 主列表 index-v1-a1.m3u（扩展名不是 .m3u8），按内容判类型",
    ),
    "known_issues": (
    ),
}
