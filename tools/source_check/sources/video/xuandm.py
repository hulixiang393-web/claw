"""xuandm（XDM动漫）· 视频源检测登记。

自动生成于 2026-11-13 的内容层复核；实测基线：
    HLS AES-128，首分片 206 + 密钥 206 可取

改这个源就改这个文件；约定见 tools/source_check/README.md。
"""

SOURCE = {
    "id": "xuandm",
    "type": "video",
    "expect": {"chapters": 2, "samples": 3},
    "baseline": "HLS AES-128，首分片 206 + 密钥 206 可取",
    "quirks": (
        "HLS 主列表里子列表是站内绝对路径，必须 urljoin（手拼会叠成 /a/b//a/b/x）",
    ),
    "known_issues": (
    ),
}
