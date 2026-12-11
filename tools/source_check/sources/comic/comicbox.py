"""comicbox（漫画盒）· 漫画源检测登记。

2026-11-13 修复：正文改为 `render_config.merge_js` 页面内拼图（调站点自己的
`recover_img_url_with_multiple_hosts` + `merge_monga`），替掉「边滚边收
canvas」——后者在视口复用 canvas 上只能收到 2/10 页（45.8s），阅读器显示残缺。

实测基线（2026-11-13，`/free-chapter/52218?t=20260415`）：
    10 张图（== div.cropped[data-src] 数量），22.3s，逐图 JPEG 魔数 FFD8

改这个源就改这个文件；约定见 tools/source_check/README.md。
"""

SOURCE = {
    "id": "comicbox",
    "type": "comic",
    "expect": {"chapters": 1, "samples": 3},
    "baseline": "正文 10 张图 22.3s（JPEG FFD8）；发现页 25 个分类 / 18 个作品；封面恢复 28/36",
    "quirks": (
        "每页都要 Playwright 渲染（Cloudflare 托管质询 + 分片解密拼图），deep 抽 1 章即可",
        "正文靠 render_config.merge_js 在页面内拼图，最多同时处理 3 页并按原页序返回；删掉它只剩 2/10 页",
        "分类标签条同样必须 Playwright（list_categories_render）；纯 HTTP 403 会让标签全空并被判「反爬拦截」",
        "封面 data-src 是混淆地址（直下 404），真实封面由站点 JS 画进 canvas → cover_render 恢复",
    ),
    "known_issues": (
    ),
}
