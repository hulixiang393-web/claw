"""czbooks（CZBooks）· 小说源检测登记。

自动生成于 2026-11-13 的内容层复核；实测基线：
    2 章正文，最少 2769 字

改这个源就改这个文件；约定见 tools/source_check/README.md。
"""

SOURCE = {
    "id": "czbooks",
    "type": "novel",
    "expect": {"chapters": 2, "samples": 3, "min_chars": 200},
    "baseline": "2 章正文，最少 2769 字",
    "quirks": (
        "首章仅 ~218 字（短章/公告），content 阶段刚过 200 字阈值；deep 抽 2 章能看到 ~2769 字",
    ),
    "known_issues": (
    ),
}
