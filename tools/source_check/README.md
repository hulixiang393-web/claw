# 源检测工具（tools/source_check）

把"这个源到底能不能用"固化成可重复执行的检测。后续再要体检，直接跑这里的命令，
不用临时写探针。

三层阶段，逐层加严：

| 阶段 | 看什么 | 判定 |
|---|---|---|
| `list` | 发现页 → 条目 URL | 能出条目（>0 条） |
| `content` | 小说取正文 / 漫画取图片 / 视频取播放地址 | 正文 ≥ 200 字；图片真取到字节；流是 `#EXTM3U` 或 `video/*`/容器魔数（占位 PNG 一律不算） |
| `deep` | 多章正文 / 逐图魔数 / HLS 主→子→首分片 | 正文字数 + CJK 占比；JPEG/PNG/WebP/GIF/AVIF；明文流校验 TS `0x47`/`ftyp`，`EXT-X-KEY:AES-128` 流校验"分片可取 + 密钥可取" |

## 目录

```
tools/source_check/
├── run.py                   CLI 入口
├── core.py                  执行器（加载登记 → 跑阶段 → 判定 → 写报告）
├── _template.py             新增源时的模板
└── sources/
    ├── novel/<id>.py        小说，一个源一个文件（14）
    ├── comic/<id>.py        漫画（11）
    └── video/<id>.py        视频（28）
```

底层实现复用 `tools/source_audit.py`（list / content 阶段）与
`tools/deep_content_check.py`（deep 阶段），这里只管"按源参数执行 + 结果判定"。

## 用法

在仓库根目录执行（Windows PowerShell 先 `$env:PYTHONIOENCODING="utf-8"`）：

```powershell
# 全部源，内容层（约 25 分钟，串行）
python -m tools.source_check.run --all --stage content --proxy http://127.0.0.1:65532

# 全部源，深抽检（逐图字节 + HLS 首分片，更慢但更硬）
python -m tools.source_check.run --all --stage deep --proxy http://127.0.0.1:65532

# 只看视频 / 只看漫画
python -m tools.source_check.run --type video --stage deep --proxy http://127.0.0.1:65532
python -m tools.source_check.run --type comic --stage content --proxy http://127.0.0.1:65532

# 单个或几个源
python -m tools.source_check.run --ids acgxmh,dm5,rouvideo --stage deep --proxy http://127.0.0.1:65532

# 三阶段全跑
python -m tools.source_check.run --all --stage list+content+deep --proxy http://127.0.0.1:65532

# 看登记表里都有谁、各自记了哪些坑
python -m tools.source_check.run --show-registry
```

报告落在 `reports/source_check/check-<时间>.json` 与 `check-<时间>.md`。
退出码：无 FAIL 为 0，有 FAIL 为 1（WARN 不算失败，方便挂 CI/定时）。

也可以直接跑脚本：`python tools\source_check\run.py --all --stage content`（会自己加 sys.path）。

## 模型辅助源维护

`tools.source_maintainer` 复用上面的 `source_check` 体检。模型只收到 FAIL 源的错误阶段摘要和发现配置白名单；报告 URL 中的签名查询、Cookie/Authorization、HTML 正文等敏感数据会在发送前剔除。已登记的 18+ 源只发送检测结果，不发送 cookies、headers 或用户书架。

```powershell
# 列表、详情/内容链路体检（阶段按需选 list+content+deep）
python -m tools.source_maintainer scan --ids jptt --stage list+content --proxy http://127.0.0.1:65532

# 用当前 DSH 模型路由提出候选（需要该 profile 已配置凭据）
python -m tools.source_maintainer propose --report reports/source_check/check-<时间>.json --model-route deepseek-official

# 或配置 OpenAI 兼容端点：CLAW_MODEL_BASE_URL、CLAW_MODEL_NAME；密钥用 CLAW_MODEL_API_KEY 环境变量

# 人工检查 reports/source_maintenance/proposal-*.json 后才显式应用
python -m tools.source_maintainer apply reports/source_maintenance/proposal-<时间>-<id>.json
python -m tools.source_maintainer rollback reports/source_maintenance/backup-<时间>-<id>.json
```

提案默认不会改源文件。只允许对 `endpoints.discovery` 下的列表 URL 和 CSS/XPath 选择器提出最多 5 项字符串改动；模型无法自行扩展补丁范围。应用前检查 JSON 指针旧值、源文件 SHA-256、路径/选择器语法及 `SourceConfig`，备份原始字节后原子替换。回滚会比对应用后哈希，源文件若有后续人工编辑则拒绝覆盖。模型不可用时，扫描、审查已有提案、应用和回滚仍可离线运行。

### 常用参数

| 参数 | 说明 |
|---|---|
| `--threads` | 默认 1。**并发会让代理抖动**（连接 reset / 429），本轮实测并发跑 45/53、串行复检全 OK——单次失败先串行复跑再判死 |
| `--timeout` | 单请求超时，默认 75s |
| `--retries` | 网络重试次数，默认 1；代理差可给 2 |
| `--proxy` | 显式代理。境外/成人站直连必失败，本机固定用 `http://127.0.0.1:65532` |
| `--save-html` | 保存列表页快照到 `reports/source_audit/snap/`（排障用） |
| `--quiet` | 不打印逐源进度 |

## 已实跑验证（2026-11-13，经系统代理 65532）

| 命令 | 结果 | 报告 |
|---|---|---|
| `--type novel --stage content` | **14/14 通过** | `reports/source_check/check-20261113-115142.md` |
| `--type comic --stage content` | **11/11 通过**（acgxmh 100 张 webp、xhentai85 258 张、comicbox 11 张） | `check-20261113-115416.md` |
| `--type video --stage content` | **26/28 通过 + 2 已知站点侧**（lxxlxx 域名不可达、rouvideo 占位 PNG） | `check-20261113-121207.md` |
| `--ids acgxmh,18av,rouvideo --stage deep` | acgxmh / 18av OK，rouvideo 自动判 WARN | `check-20261113-114410.md` |

报告文件在 `reports/source_check/`，命名 `check-<时间>.json`（原始记录）与 `.md`（人看）。
已有 JSON 想换格式重出 markdown，用 `--regen <check-xxx.json>`，不联网。

## 结论含义

| 结论 | 含义 | 要做什么 |
|---|---|---|
| `OK` | 该阶段通过 | 无 |
| `WARN` | 失败但命中该源登记的 `known_issues`（站点侧：域名挂了、CDN 删了文件、返回占位图） | 不是本地能修的，报告里会列原因；站点恢复后重新跑一次确认 |
| `FAIL` | 失败且不是已知站点问题 | 看 `fault` + `detail`：`NO_DISCOVERY`/`NO_DETAIL`/`NO_CHAPTER` 看配置，`SHORT_TEXT`/`IMAGE_*`/`STREAM_*` 看内容层，`ANTIBOT` 看反爬判定 |

判定顺序：任一阶段 `FAIL` → 整源 `FAIL`；否则有 `WARN` → `WARN`；否则 `OK`。

## 每个源的文件长什么样

```python
SOURCE = {
    "id": "dm5",
    "type": "comic",
    "expect": {"chapters": 2, "samples": 3},     # deep 抽几章 / content 换几个样本
    "baseline": "30 张图，实取格式 206:jpeg; 206:jpeg",   # 上次实测证据
    "quirks": (
        "首个分类首条常是版权受限壳页 → 发现页固定用「完结」分类",
        "旧章节图会被 CDN 清理（首图 404，后续图正常）",
    ),
    "known_issues": (
        {"contains": "首张取不到字节",
         "reason": "该话旧图已被 CDN 清理（后续图正常）——站点侧"},
    ),
}
```

- `expect.samples`：`content` 阶段最多换几个列表样本（视频站死链、漫画站图集贴很常见）
- `known_issues[].contains`：拿失败记录的 JSON 文本做子串匹配，命中即 `WARN`
- `quirks`：给后来的人看的坑（渲染方式 / 加密 / 反爬 / TLS 指纹 / Referer 要求）

## 新增一个源

1. 复制 `tools/source_check/_template.py` 到 `sources/<novel|comic|video>/<id>.py`，文件名与 `sources/<id>.json` 的 `$id` 一致；
2. 填 `SOURCE["id"] / ["type"] / ["baseline"]`；
3. 先跑 `--ids <id> --stage deep` 拿实测数字，再回填 `baseline`；
4. 站点侧问题写进 `known_issues`（宁可在报告里显示 WARN，也不要让它冒充 OK）。

未登记的源会被 `--all` 跳过并在日志里点名，不会静默漏检。

## 显示/播放层验收（tools/verify_source_display.py）

上面三层只验「取得到」，不验「上得上屏」。要证明用户真能看到画面/正文，跑 GUI
层验收——真实 `NovelView` / `ComicView` / `VideoView`（离屏 Qt）+ 真实框架对象，
等视图自己把内容渲染出来再判定：

```powershell
# 小说：正文 ≥ 200 字且无假字（韩文/私用区/增补区）
python tools\verify_source_display.py --ids rousewu

# 漫画：页数 > 0 且至少一张图真的解出像素（上屏）
python tools\verify_source_display.py --ids comicbox --deadline 400 --image-deadline 240

# 视频：选集数 > 0（取流在 VideoView 内完成）
python tools\verify_source_display.py --ids lxxlxx
```

退出码：全通过 0，有失败 1。判定看视图对象状态（`_images` / `_fragment_text_labels`
/ `_episodes` + pixmap 是否非空），不是 HTTP 状态码。

发现页（分类标签条 + 作品卡片）单独验收——用户看到的就是这一屏：

```powershell
python tools\verify_source_discover.py --ids comicbox           # 分类 25 个 / 作品 18 个
python tools\verify_source_discover.py --ids comicbox,rousewu --timeout 200
```

它驱动真实 `DiscoverPage`：切源 → 等分类条与作品上屏 → 读 `cat_container` 按钮文本、
`_work_count`、状态栏，并检查有没有被判成「被站点反爬拦截」。分类条空 + 拦截提示
正是「源像失效/像要登录」的典型表现。

## 本工具发现的真实问题（示例，供排查时对照）

- **视口复用 canvas 漏页**：`comicbox` 一话 10 页，滚动收集只拿到 2 页（45.8s），阅读器显示残缺 → 改 `render_config.merge_js` 页面内一次拼完（10/10 页，22.3s）；
- **代理出口拖死本站**：`rousewu` 经系统代理 3/6 ReadTimeout，直连 6/6 通且更快 → `transports.direct: true`；
- **视频占位图假通过**：`rouvideo` 播放地址 206 但返回 `image/png`——`content` 阶段现在会判 `STREAM_UNREACHABLE`；
- **反爬词误伤**：`waf` 裸子串把作者名 `wafflensfw` 当拦截页 → 框架改整词匹配；
- **HLS 全判错**：AES-128 分片是密文，按 TS `0x47` 校验必然失败 → 加密流改判"分片 + 密钥"；
- **防盗链 403**：部分 CDN 对"自己当 Referer"的请求 403（kanav）→ 分片用页面 Referer；
- **路径叠加**：手拼 base 会把 `/a/b` + `/a/b/x` 变成 `/a/b//a/b/x` → `urljoin`。

## 相关文档

- 本轮完整证据与逐源修复清单：`reports/source_audit/CONTENT-REPORT.md`
- 首轮可用性检测（52/53）：`reports/source_audit/SOURCE-AUDIT-REPORT.md`
