"""rousewu（肉色屋(m)）· 小说源检测登记。

实测基线：
    2 章正文，最少 3006 字（2026-11-13 复检 3079 / 3006 字）

2026-11-13 修复：`transports.direct: true` 强制直连。本站经系统代理 3/6 次
ReadTimeout，直连 6/6 通且更快（6–21s/页）——原文「详情能开、正文转圈」就是
代理出口对本站不稳造成的。注意本源 TTFB 本身慢，检测要用 `--retries 2`。

改这个源就改这个文件；约定见 tools/source_check/README.md。
"""

SOURCE = {
    "id": "rousewu",
    "type": "novel",
    "expect": {"chapters": 2, "samples": 3, "min_chars": 200},
    "baseline": "2 章正文，最少 3006 字（直连）；详情 5.2s（目录页并发预取，原 21.9s）；发现页 16 分类 / 18 作品",
    "quirks": (
        "transports.direct=true：走代理会 3/6 ReadTimeout，不要加 --proxy 复检本源",
        "站点头部谎报 ISO-8859-1，靠 transports.charset=utf-8 解码",
        "正文页 TTFB 抖动 1.6–24s（源站限速），别靠加 retries 硬堆",
    ),
    "known_issues": (
    ),
}
