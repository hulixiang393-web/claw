"""heavy-r（Heavy-R）· 视频源检测登记。

自动生成于 2026-11-13 的内容层复核；实测基线：
    直链 206 mp4

改这个源就改这个文件；约定见 tools/source_check/README.md。
"""

SOURCE = {
    "id": "heavy-r",
    "type": "video",
    "expect": {"chapters": 2, "samples": 3},
    "baseline": "直链 206 mp4",
    "quirks": (
        "直链 mp4，需 UA",
    ),
    "known_issues": (
    ),
}
