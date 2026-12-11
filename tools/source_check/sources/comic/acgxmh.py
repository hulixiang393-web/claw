"""acgxmh（ACG漫画网）· 漫画源检测登记。

自动生成于 2026-11-13 的内容层复核；实测基线：
    40 张图，实取格式 206:webp; 206:webp

改这个源就改这个文件；约定见 tools/source_check/README.md。
"""

SOURCE = {
    "id": "acgxmh",
    "type": "comic",
    "expect": {"chapters": 2, "samples": 3},
    "baseline": "40 张图，实取格式 206:webp; 206:webp",
    "quirks": (
        "反爬词表里的 waf 曾把作者名 wafflensfw 当拦截页（框架已改整词匹配）",
        "首个列表样本常是「动画/图集」条目（0 图），content/deep 会自动换样本",
        "图片 CDN 需 UA + 站点 Referer，缺 UA 会 403",
    ),
    "known_issues": (
    ),
}
