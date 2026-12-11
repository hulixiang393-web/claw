"""rouvideo（Rou.video）· 视频源检测登记。

自动生成于 2026-11-13 的内容层复核；实测基线：
    2026-11-13：/api/hls/{id} 302 到 CDN 签名路径，返回 image/png 占位图（无法证实可播）

改这个源就改这个文件；约定见 tools/source_check/README.md。
"""

SOURCE = {
    "id": "rouvideo",
    "type": "video",
    "expect": {"chapters": 2, "samples": 3},
    "baseline": "2026-11-13：/api/hls/{id} 302 到 CDN 签名路径，返回 image/png 占位图（无法证实可播）",
    "quirks": (
        "详情播放器数据是 SSR 的 ev:$R[d,k] Base64 + 字节移位 JSON，videoUrl=/api/hls/{id}",
        "该接口 302 到 CDN 签名路径 {id}-720/index.png?exp=&auth=",
    ),
    "known_issues": (
        {"contains": ("image/png", "占位", "placeholder",), "reason": "CDN 签名路径对当前出口返回占位 PNG（128x160/192x96），无签名 401、乱路径 400 fetch error——站点侧，需真实播放器复核" },
    ),
}
