"""xhentai85（無限動漫H（xhentai85））· 漫画源检测登记。

自动生成于 2026-11-13 的内容层复核；实测基线：
    483 张图，实取格式 206:jpeg; 206:jpeg

改这个源就改这个文件；约定见 tools/source_check/README.md。
"""

SOURCE = {
    "id": "xhentai85",
    "type": "comic",
    "expect": {"chapters": 2, "samples": 3},
    "baseline": "483 张图，实取格式 206:jpeg; 206:jpeg",
    "quirks": (
        "单话图量大（几百张 webp），deep 抽 1-2 章",
    ),
    "known_issues": (
    ),
}
