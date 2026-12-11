"""trtag（提线影院(trtag)）· 视频源检测登记。

自动生成于 2026-11-13 的内容层复核；实测基线：
    HLS AES-128，首分片 206 + 密钥 200 可取

改这个源就改这个文件；约定见 tools/source_check/README.md。
"""

SOURCE = {
    "id": "trtag",
    "type": "video",
    "expect": {"chapters": 2, "samples": 3},
    "baseline": "HLS AES-128，首分片 206 + 密钥 200 可取",
    "quirks": (
        "HLS AES-128，分片在 p.hhwenjian.com:65 非标准端口",
    ),
    "known_issues": (
    ),
}
