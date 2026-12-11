"""h-comic（H-Comic（成人漫畫））· 漫画源检测登记。

自动生成于 2026-11-13 的内容层复核；实测基线：
    20 张图，实取格式 206:webp; 206:webp

改这个源就改这个文件；约定见 tools/source_check/README.md。
"""

SOURCE = {
    "id": "h-comic",
    "type": "comic",
    "expect": {"chapters": 2, "samples": 3},
    "baseline": "20 张图，实取格式 206:webp; 206:webp",
    "quirks": (
    ),
    "known_issues": (
    ),
}
