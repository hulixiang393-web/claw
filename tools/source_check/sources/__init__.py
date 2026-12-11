"""源检测登记包（tools/source_check/sources）。

一个源一个文件，按类型分目录：

    sources/novel/<id>.py    小说（正文）
    sources/comic/<id>.py    漫画（图片）
    sources/video/<id>.py    视频（播放流）

每个文件只声明一个 `SOURCE` 字典，必需字段：
    id      源 id（必须与 sources/<id>.json 的 $id 一致）
    type    novel | comic | video
可选字段：
    expect        {"chapters": 2, "samples": 3, "min_chars": 200}
    baseline      本文件写入时的实测证据（给后来的人看）
    quirks        该源的坑（渲染方式、加密、反爬、TLS 指纹……）
    known_issues  ({"contains": "特征串", "reason": "为什么是站点侧"}, ...)
                  —— 命中即判 WARN 而不是 FAIL，但报告里照样列出来

新增源：复制 `tools/source_check/_template.py` 到对应目录改名即可。
"""
