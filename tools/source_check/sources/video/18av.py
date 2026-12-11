"""18av（18AV）· 视频源检测登记。

自动生成于 2026-11-13 的内容层复核；实测基线：
    HLS AES-128，首分片 206 + 密钥 206 可取

改这个源就改这个文件；约定见 tools/source_check/README.md。
"""

SOURCE = {
    "id": "18av",
    "type": "video",
    "expect": {"chapters": 2, "samples": 3},
    "baseline": "旧域名稳定返回迁址提示，尚无可验证新地址",
    "known_issues": (
        "当前配置域名 https://18av.mm-cg.com/zh/ 的 HTTP 与浏览器结果均为标题‘请换新网址’，无链接或自动跳转。更新前不得按原旧域名成功基线判失败。",
    ),
    "quirks": (
        "HLS AES-128：分片是密文，判可用要同时取到密钥（aavv.vv）",
    ),
    "known_issues": (
    ),
}
