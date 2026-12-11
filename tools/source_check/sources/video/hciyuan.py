"""hciyuan（H次元(h-ciyuan)）· 视频源检测登记。

自动生成于 2026-11-13 的内容层复核；实测基线：
    HLS，首分片 206，魔数 ts

改这个源就改这个文件；约定见 tools/source_check/README.md。
"""

SOURCE = {
    "id": "hciyuan",
    "type": "video",
    "expect": {"chapters": 2, "samples": 3},
    "baseline": "HLS，首分片 206，魔数 ts",
    "quirks": (
        "播放页需渲染拿源（render），单条目偶发渲染超时",
    ),
    "known_issues": (
    ),
}
