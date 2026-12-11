"""eporner（Eporner）· 视频源检测登记。

自动生成于 2026-11-13 的内容层复核；实测基线：
    直链 206 mp4

改这个源就改这个文件；约定见 tools/source_check/README.md。
"""

SOURCE = {
    "id": "eporner",
    "type": "video",
    "expect": {"chapters": 2, "samples": 3},
    "baseline": "直链 206 mp4",
    "quirks": (
        "反爬误判高发源：详情页内联 JS 含 shouldLoadReCaptcha，框架已改为剥 script 后再判（_strip_script_style）",
        "配置 progressive: true，否则 merged 分支会先下整片再合并",
        "签名直链绑定代理出口 IP（…_23.251.43.224_…），必须取流即播",
    ),
    "known_issues": (
    ),
}
