"""dm5（动漫屋(DM5)）· 漫画源检测登记。

自动生成于 2026-11-13 的内容层复核；实测基线：
    30 张图，实取格式 206:jpeg; 206:jpeg

改这个源就改这个文件；约定见 tools/source_check/README.md。
"""

SOURCE = {
    "id": "dm5",
    "type": "comic",
    "expect": {"chapters": 2, "samples": 3},
    "baseline": "30 张图，实取格式 206:jpeg; 206:jpeg",
    "quirks": (
        "首个分类首条常是版权受限壳页 → 发现页固定用「完结」分类",
        "旧章节图会被 CDN 清理（首图 404，后续图正常），巡检换前 3 张判",
    ),
    "known_issues": (
        {"contains": "首张取不到字节", "reason": "该话旧图已被 CDN 清理（后续图正常）——站点侧" },
    ),
}
