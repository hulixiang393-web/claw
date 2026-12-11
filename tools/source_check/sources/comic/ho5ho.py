"""ho5ho（HO5HO（全彩成人漫畫））· 漫画源检测登记。

自动生成于 2026-11-13 的内容层复核；实测基线：
    31 张图，实取格式 206:jpeg; 206:jpeg

改这个源就改这个文件；约定见 tools/source_check/README.md。
"""

SOURCE = {
    "id": "ho5ho",
    "type": "comic",
    "expect": {"chapters": 2, "samples": 3},
    "baseline": "31 张图，实取格式 206:jpeg; 206:jpeg",
    "quirks": (
        "首个分类首条是纯文字「故事贴」（0 张 <img>）→ 发现页固定用「無碼」标签列表",
    ),
    "known_issues": (
    ),
}
