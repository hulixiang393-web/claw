"""archiveorg（Archive.org）· 视频源检测登记。

自动生成于 2026-11-13 的内容层复核；实测基线：
    直链 206 mp4

改这个源就改这个文件；约定见 tools/source_check/README.md。
"""

SOURCE = {
    "id": "archiveorg",
    "type": "video",
    "expect": {"chapters": 2, "samples": 3},
    "baseline": "直链 206 mp4",
    "quirks": (
        "发现页走 advancedsearch（fl 必须是逗号串 identifier,title）+ classic_tv 合集",
        "合集条目只能播其中一个文件；episode.format=best + progressive",
    ),
    "known_issues": (
        {"contains": "play-av tag not found", "reason": "条目级 yt-dlp 解析失败（约 1/8，站点侧）" },
        {"contains": "entries=0", "reason": "identifier 是整季文件集合，yt-dlp 只挑一个文件（站点侧）" },
    ),
}
