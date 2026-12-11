"""bookstack（BookStack）· 小说源检测登记。

自动生成于 2026-11-13 的内容层复核；实测基线：
    2 章正文，最少 15753 字

改这个源就改这个文件；约定见 tools/source_check/README.md。
"""

SOURCE = {
    "id": "bookstack",
    "type": "novel",
    "expect": {"chapters": 2, "samples": 3, "min_chars": 200},
    "baseline": "2 章正文，最少 15753 字",
    "quirks": (
    ),
    "known_issues": (
    ),
}
