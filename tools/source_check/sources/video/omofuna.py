"""omofuna（Omofun动漫）· 视频源检测登记。

自动生成于 2026-11-13 的内容层复核；实测基线：
    HLS，首分片 206，魔数 ts

改这个源就改这个文件；约定见 tools/source_check/README.md。
"""

SOURCE = {
    "id": "omofuna",
    "type": "video",
    "expect": {"chapters": 2, "samples": 3},
    "baseline": "HLS，首分片 206，魔数 ts",
    "quirks": (
        "HLS 明文，直链偶发 504（重试即可）",
    ),
    "known_issues": (
    ),
}
