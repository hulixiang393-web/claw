"""91pornacomic（91Porn动漫(91porna)）· 视频源检测登记。

自动生成于 2026-11-13 的内容层复核；实测基线：
    HLS AES-128，首分片 206 + 密钥 206 可取

改这个源就改这个文件；约定见 tools/source_check/README.md。
"""

SOURCE = {
    "id": "91pornacomic",
    "type": "video",
    "expect": {"chapters": 2, "samples": 3},
    "baseline": "HLS AES-128，首分片 206 + 密钥 206 可取",
    "quirks": (
        "播放地址走 POST /api/videos/{video_key}/playback（GET 405），id 在 query 串 → 配置用 id_regex 提取",
    ),
    "known_issues": (
    ),
}
