"""manben（满本网）· 漫画源检测登记。

自动生成于 2026-11-13 的内容层复核；实测基线：
    17 张图，实取格式 206:jpeg; 206:jpeg

改这个源就改这个文件；约定见 tools/source_check/README.md。
"""

SOURCE = {
    "id": "manben",
    "type": "comic",
    "expect": {"chapters": 2, "samples": 3},
    "baseline": "17 张图，实取格式 206:jpeg; 206:jpeg",
    "quirks": (
        "站点会 reset 本机代理连接 → 配置标 direct，渲染也必须直连",
    ),
    "known_issues": (
    ),
}
