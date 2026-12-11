"""wnacg（绅士漫画(wnacg)）· 漫画源检测登记。

自动生成于 2026-11-13 的内容层复核；实测基线：
    80 张图，实取格式 200:jpeg; 200:jpeg

改这个源就改这个文件；约定见 tools/source_check/README.md。
"""

SOURCE = {
    "id": "wnacg",
    "type": "comic",
    "expect": {"chapters": 2, "samples": 3},
    "baseline": "80 张图，实取格式 200:jpeg; 200:jpeg",
    "quirks": (
        "图片 CDN img5.qy0.ru 有防盗链：必须带 UA + 站点 Referer，否则 403 返回 HTML",
        "详情页 → 阅读页要 entry_link_selector（/photos-index → /photos-view）",
    ),
    "known_issues": (
    ),
}
