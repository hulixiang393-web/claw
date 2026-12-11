"""18mh-video（禁漫视频(18mh)）· 视频源检测登记。

自动生成于 2026-11-13 的内容层复核；实测基线：
    HLS AES-128，首分片 206 + 密钥 206 可取

改这个源就改这个文件；约定见 tools/source_check/README.md。
"""

SOURCE = {
    "id": "18mh-video",
    "type": "video",
    "expect": {"chapters": 2, "samples": 3},
    "baseline": "HLS AES-128，首分片 206 + 密钥 206 可取",
    "quirks": (
        "HLS AES-128 + auth_key 时效签名",
    ),
    "known_issues": (
    ),
}
