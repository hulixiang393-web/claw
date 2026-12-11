"""qk17（17K小说）· 小说源检测登记。

自动生成于 2026-11-13 的内容层复核；实测基线：
    2 章正文，最少 3392 字

改这个源就改这个文件；约定见 tools/source_check/README.md。
"""

SOURCE = {
    "id": "qk17",
    "type": "novel",
    "expect": {"chapters": 2, "samples": 3, "min_chars": 200},
    "baseline": "2 章正文，最少 3392 字",
    "quirks": (
        "api.17k.com 对本机 requests/httpx 的 OpenSSL ClientHello 全站 405（阿里云 WAF），curl.exe(Schannel)/浏览器正常 → TLS 指纹级反爬",
        "旧 API 配置存档在 sources/qk17.json 的 api_endpoints_disabled_2026_11_13，装 curl_cffi + impersonate 后可改回键名恢复",
        "VIP 章免登录只有 1-2 段预览，深抽检会换章",
    ),
    "known_issues": (
    ),
}
