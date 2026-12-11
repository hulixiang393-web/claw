"""favcomic（喜漫漫画）· 漫画源检测登记。

自动生成于 2026-11-13 的内容层复核；实测基线：
    221 张图，实取格式 inline:image/jpeg; inline:image/jpeg

改这个源就改这个文件；约定见 tools/source_check/README.md。
"""

SOURCE = {
    "id": "favcomic",
    "type": "comic",
    "expect": {"chapters": 2, "samples": 3},
    "baseline": "221 张图，实取格式 inline:image/jpeg; inline:image/jpeg",
    "quirks": (
        "图片多 inline base64，按长度判",
        "2026-12-01：主站 www 和图片 CDN 子域名均返回 NXDOMAIN，等待源站恢复或发布新地址",
    ),
    "known_issues": (
    ),
}
