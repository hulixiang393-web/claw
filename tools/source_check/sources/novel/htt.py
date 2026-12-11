"""htt（和图书）· 小说源检测登记。

自动生成于 2026-11-13 的内容层复核；实测基线：
    2 章正文，最少 2637 字

改这个源就改这个文件；约定见 tools/source_check/README.md。
"""

SOURCE = {
    "id": "htt",
    "type": "novel",
    "expect": {"chapters": 2, "samples": 3, "min_chars": 200},
    "baseline": "2 章正文，最少 2637 字",
    "quirks": (
        "站点在 Cloudflare 后：本机直连恒 403（JS 质询），经代理出站是 SSR",
        "详情/正文 render=playwright_fallback + http_probe，静态页命中就不起浏览器",
        "发现页用小说库 /book/index.php（16 条/页）与榜单 /top/index.php",
    ),
    "known_issues": (
    ),
}
