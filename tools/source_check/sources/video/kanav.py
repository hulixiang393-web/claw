"""kanav（KanAV（迅雷影视AV））· 视频源检测登记。

自动生成于 2026-11-13 的内容层复核；实测基线：
    HLS，首分片 206，魔数 ts

改这个源就改这个文件；约定见 tools/source_check/README.md。
"""

SOURCE = {
    "id": "kanav",
    "type": "video",
    "expect": {"chapters": 2, "samples": 3},
    "baseline": "HLS，首分片 206，魔数 ts",
    "quirks": (
        "CDN cdn.11yun.space 对「自己当 Referer」的请求直接 403 防盗链 → 取分片要用页面 Referer",
    ),
    "known_issues": (
    ),
}
