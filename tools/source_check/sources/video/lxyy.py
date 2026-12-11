"""lxyy（洛雪TV）· 视频源检测登记。

自动生成于 2026-11-13 的内容层复核；实测基线：
    HLS，首分片 206，魔数 ts

改这个源就改这个文件；约定见 tools/source_check/README.md。
"""

SOURCE = {
    "id": "lxyy",
    "type": "video",
    "expect": {"chapters": 2, "samples": 3},
    "baseline": "HLS，首分片 206，魔数 ts",
    "quirks": (
        "qilin 首页 action=home 固定回官采源（无直链）→ 用 action=search&source=mj 当发现页",
        "jl 的 94 镜像对非浏览器出口 403 → media.url_rewrite 主机改写",
    ),
    "known_issues": (
    ),
}
