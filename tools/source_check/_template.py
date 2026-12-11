"""（模板）复制本文件到 sources/<type>/<source_id>.py 后改这几处。

复制步骤：
    1. 文件名改成源 id（与 sources/<id>.json 的 $id 一致）；
    2. 改 SOURCE["id"] / ["type"]；
    3. 填 baseline：你验证时看到的具体数字（多少字、多少张图、分片状态码）；
    4. 填 quirks：这源有什么坑（渲染 / 加密 / 反爬 / 直连 / TLS 指纹）；
    5. 站点侧问题写进 known_issues —— 命中则判 WARN，报告里照样列出。

约定细节见 tools/source_check/README.md。
"""

SOURCE = {
    "id": "EXAMPLE_ID",
    "type": "novel",          # novel | comic | video
    "expect": {
        "chapters": 2,        # deep 阶段抽几章/几集
        "samples": 3,         # content 阶段最多换几个样本
        "min_chars": 200,     # 小说正文最少字符数
    },
    "baseline": "2026-11-13：正文 2637 字（deep 抽 2 章）",
    "quirks": (
        "示例：正文页经代理出站即 SSR，render=playwright_fallback，静态页命中就不起浏览器",
    ),
    "known_issues": (
        # {"contains": "image/png", "reason": "CDN 对代理出口返回占位图（站点侧）"},
    ),
}
