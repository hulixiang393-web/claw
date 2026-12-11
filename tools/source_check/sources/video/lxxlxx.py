"""lxxlxx（Lxxlx（LXXLXX 标签站））· 视频源检测登记。

实测基线：
    2026-10-29：列表/详情/三段取流链可用（mp4 直链，媒体域按地域限制）
    2026-11-13：上游整体宕机 —— .com/.net/.cc/.pro 全 522 或读超时（站点侧）

11-13 排查结论（一次查清，别再重复猜域名）：同名变体 lxxlxx.xyz 是无关的台湾
视讯停放站、lxxlxx.ws 是域名停放页、lxxlx.com 同样 522，均非镜像；直连与经
系统代理结果一致；http 与 https 一致 → Cloudflare 边缘正常、源站失联。
故本源的「不可用」属站点侧，本地只保留配置与快速失败（timeout 12 / retries 1）。

改这个源就改这个文件；约定见 tools/source_check/README.md。
"""

SOURCE = {
    "id": "lxxlxx",
    "type": "video",
    "expect": {"chapters": 2, "samples": 3},
    "baseline": "2026-11-13：.com/.net/.cc/.pro 全 522/超时（源站失联，站点侧）",
    "quirks": (
        "域名长期 522/超时；Wayback 显示 .cc 快照比 .com 新 → 站点恢复后把 base_url 换到 .cc",
        "快速失败：transports.timeout 12 / retries 1，上游死时 20s 内报错（原 78s）",
    ),
    "known_issues": (
        {"contains": "timeout", "reason": "域名 .com/.net/.cc/.pro 均不可达（522/超时）——源站失联，站点侧" },
        {"contains": "522", "reason": "Cloudflare 522 源站超时——站点侧" },
        {"contains": "connection", "reason": "域名不可达——站点侧" },
    ),
}
