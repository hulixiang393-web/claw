"""18mh-novel（禁漫小说(18mh)）· 小说源检测登记。

自动生成于 2026-11-13 的内容层复核；实测基线：
    1 章正文，最少 48971 字

改这个源就改这个文件；约定见 tools/source_check/README.md。
"""

SOURCE = {
    "id": "18mh-novel",
    "type": "novel",
    "expect": {"chapters": 1, "samples": 3, "min_chars": 200},
    "baseline": "1 章正文，最少 48971 字",
    "quirks": (
        "单章超长（约 4.9 万字），deep 抽 1 章即可",
    ),
    "known_issues": (
    ),
}
