"""badnews（bad.news动漫）· 视频源检测登记。

自动生成于 2026-11-13 的内容层复核；实测基线：
    直链 206 mp4

改这个源就改这个文件；约定见 tools/source_check/README.md。
"""

SOURCE = {
    "id": "badnews",
    "type": "video",
    "expect": {"chapters": 2, "samples": 3},
    "baseline": "直链 206 mp4",
    "quirks": (
        "列表每次请求重排，首条每次不同；个别条目 mp4 已被 CDN 删除",
        "播放地址选择器 4 级 fallback（当前 DOM → 去 class → <source>/<video src>）",
    ),
    "known_issues": (
        {"contains": "404", "reason": "该条目 mp4 已从 CDN 删除（同 hash 封面仍 206）——站点侧" },
        {"contains": "not found", "reason": "该条目 mp4 已从 CDN 删除——站点侧" },
    ),
}
