"""18mh（禁漫天堂(18mh)）· 漫画源检测登记。

自动生成于 2026-11-13 的内容层复核；实测基线：
    14 张图，实取格式 inline:image/jpeg; inline:image/jpeg

改这个源就改这个文件；约定见 tools/source_check/README.md。
"""

SOURCE = {
    "id": "18mh",
    "type": "comic",
    "expect": {"chapters": 2, "samples": 3},
    "baseline": "14 张图，实取格式 inline:image/jpeg; inline:image/jpeg",
    "quirks": (
        "图片部分为 inline base64（解密后内联），deep 按 inline 长度判",
    ),
    "known_issues": (
    ),
}
