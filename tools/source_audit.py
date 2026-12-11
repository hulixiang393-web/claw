"""源巡检（source_audit.py）。

逐源跑「列表 / 详情 / 搜索」阶段，产出可复现的故障报告，供人工或 agent 定位
「为什么坏」（网络/DNS/反爬/结构变更/接口变更），修完再用同一工具复检。

用法：
    python tools/source_audit.py --all --stage list --threads 6
    python tools/source_audit.py --ids 69vj,18mh --stage list,detail
    python tools/source_audit.py --all --stage list --only-broken reports/source_audit/xxx.json
    python tools/source_audit.py --ids lxyy --stage list --save-html

输出：
    reports/source_audit/audit-<ts>.json   逐源明细（含 html 快照路径）
    reports/source_audit/audit-<ts>.md     人读汇总表
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import threading
import time
import traceback
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from urllib.parse import urljoin

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from framework.config import SourceConfig  # noqa: E402
from framework.content import Content  # noqa: E402
from framework.decrypter import Decrypter  # noqa: E402
from framework.discovery import Discovery  # noqa: E402
from framework.errors import SourceError  # noqa: E402
from framework.http import AntiScrapeError, HttpClient, NetworkDefaults  # noqa: E402
from framework.parser import Parser  # noqa: E402
from framework.search import Search  # noqa: E402
from framework.selfcheck import StructureChecker  # noqa: E402
from framework.source_manager import SourceManager  # noqa: E402

REPORTS = ROOT / "reports" / "source_audit"
SNAPS = REPORTS / "snap"

# 反爬/拦截页特征（比 selfcheck 的更宽：含 CF/WAF 常见串）
ANTIBOT_MARKERS = (
    "just a moment", "attention required", "__cf_chl", "cf-chl", "challenge-platform",
    "captcha", "geetest", "robot check", "verify you are human", "checking your browser",
    "access denied", "you have been blocked", "enable javascript and cookies",
    "acw_sc__v2", "aliyunwaf", "var arg1=", "riskcontrol",
    "验证码", "安全验证", "访问验证", "人机验证", "请求被拒绝", "访问过于频繁",
    "访问频率过高", "请求过于频繁",
)

_print_lock = threading.Lock()


def log(msg: str) -> None:
    with _print_lock:
        print(msg, flush=True)


# --------------------------------------------------------------------------- #
# 运行时
# --------------------------------------------------------------------------- #
class Runtime:
    def __init__(self, timeout: float, retries: int, proxy: str | None = None):
        # 显式 proxy 永远优先且不做探活：巡检要的是「稳定复现」，
        # 交给框架的自动系统代理探测会在并发失败时整体停用代理 → 境外源全超时。
        self.http = HttpClient(
            sleeper=time.sleep,
            defaults=NetworkDefaults(timeout=timeout, retries=retries, interval_ms=0, proxy=proxy),
        )
        self.parser = Parser()
        self.checker = StructureChecker(self.http, self.parser, default_strategy="off")
        self.discovery = Discovery(self.http, self.parser, self.checker)
        # 与 GUI 一致（gui/app.py: Content(..., Decrypter(http), ...)）：少了 decrypter，
        # 任何「播放地址/图片/正文需解密」的源都会假失败（kanav 报
        # 「播放地址不可访问（已尝试 0 个候选）」、18mh 加密图解不出来）。
        self.content = Content(self.http, self.parser, self.checker, Decrypter(self.http))
        self.search = Search(self.http, self.parser, self.discovery, concurrent=1)


def load_sources(ids: list[str] | None) -> list[SourceConfig]:
    mgr = SourceManager(sources_dir=ROOT / "sources")
    all_sources = mgr.all(include_adult=True)
    if ids:
        wanted = {i.strip() for i in ids if i.strip()}
        missing = wanted - {s.source_id for s in all_sources}
        for m in sorted(missing):
            log(f"[warn] 未知源：{m}")
        return [s for s in all_sources if s.source_id in wanted]
    return all_sources


# --------------------------------------------------------------------------- #
# 阶段：列表
# --------------------------------------------------------------------------- #
def list_template(source: SourceConfig) -> str:
    """发现列表入口模板（保留 {page} 占位，交给框架分页）。

    必须把**模板**喂给 Discovery.list_works：框架的 _build_page_url 依赖
    URL 里的 {page} 占位。巡检器若先把 {page} 替换成 1 再调用，框架会判定
    「URL 里没有页码位」而补一个 ?page=1 后缀，路径分页站（heavy-r 等）会
    返回空列表——工具自己造出来的假故障。
    """
    disc = source.get_discovery_config() or {}
    cats = (disc.get("list_item") or {}).get("categories") or []
    if cats:
        rel = cats[0].get("url") or ""
        if rel:
            return str(rel)
    rel = (
        disc.get("works_list_url")
        or disc.get("list_url")
        or disc.get("list_categories_url")
        or ((source.raw.get("api_endpoints") or {}).get("discovery") or {}).get("url")
        or ""
    )
    return str(rel)


def list_url(source: SourceConfig) -> str:
    """发现列表入口（第一页绝对 URL，仅用于记录/展示）。"""
    rel = list_template(source)
    base = source.base_url or source.homepage
    if not rel or not base:
        return ""
    url = rel if rel.startswith("http") else urljoin(base, rel)
    url = re.sub(r"\{page\}", "1", url, flags=re.I)
    url = re.sub(r"\{[^{}]*\}", "", url)
    return url


def snap_html(source: SourceConfig, url: str, rt: Runtime, tag: str) -> dict:
    """抓一份 HTML 快照，返回诊断信息（状态/长度/反爬特征/选择器命中线索）。"""
    info: dict = {"url": url, "html_len": 0, "antibot": "", "snap": "", "http_status": None}
    if not url:
        return info
    try:
        info["http_status"] = rt.http.get_status(
            url, headers=source.request_headers(), timeout=_timeout(source, rt)
        )
    except Exception as exc:  # noqa: BLE001
        info["http_status"] = f"err:{type(exc).__name__}"
    try:
        html = rt.http.get_text(
            url,
            headers=source.request_headers(),
            timeout=_timeout(source, rt),
            retries=0,
            encoding=source.transports().get("charset"),
        )
    except Exception as exc:  # noqa: BLE001
        info["error"] = f"{type(exc).__name__}: {exc}"[:300]
        return info
    info["html_len"] = len(html or "")
    head = (html or "")[:30000].lower()
    hits = [m for m in ANTIBOT_MARKERS if m in head]
    info["antibot"] = ",".join(hits[:4])
    SNAPS.mkdir(parents=True, exist_ok=True)
    path = SNAPS / f"{source.source_id}-{tag}-{int(time.time())}.html"
    try:
        path.write_text(html[:2_000_000], encoding="utf-8")
        info["snap"] = str(path.relative_to(ROOT))
    except OSError:
        pass
    return info


def selector_probe(source: SourceConfig, html: str, rt: Runtime) -> dict:
    """结构疑似变更时，给出「配置选择器命中数 / 页面近似线索」。"""
    disc = source.get_discovery_config() or {}
    wl = disc.get("works_list_item") or disc.get("list_item") or {}
    root = wl.get("root_selector") or {}
    out: dict = {"configured": root.get("css") or root.get("xpath") or "", "configured_hits": 0}
    if not html:
        return out
    doc = rt.parser.parse(html)
    if out["configured"]:
        try:
            out["configured_hits"] = len(rt.parser.extract(doc, root))
        except Exception:  # noqa: BLE001
            out["configured_hits"] = -1
    # 近似线索：页面里出现最多的 a[href] 父容器 class（帮助人工改选择器）
    hints: dict[str, int] = {}
    for node in doc.xpath("//a[@href]") if hasattr(doc, "xpath") else []:
        try:
            parent = node.getparent()
            cls = (parent.get("class") or "").strip()
            tag = parent.tag if isinstance(parent.tag, str) else ""
            if cls:
                key = f"{tag}.{cls.split()[0]}"
                hints[key] = hints.get(key, 0) + 1
        except Exception:  # noqa: BLE001
            continue
    out["hints"] = sorted(hints.items(), key=lambda kv: -kv[1])[:8]
    return out


def _timeout(source: SourceConfig, rt: Runtime) -> float:
    return float(source.transports().get("timeout") or 12.0)


def audit_list(source: SourceConfig, rt: Runtime, save_html: bool) -> dict:
    template = list_template(source)
    url = list_url(source)
    res: dict = {
        "source_id": source.source_id,
        "name": source.source_name,
        "type": source.content_type,
        "adult": bool(source.adult),
        "enabled": bool(source.enabled),
        "base_url": source.base_url,
        "list_url": url,
        "list_template": template,
        "stage": "list",
        "ok": False,
        "items": 0,
        "fault": "",
        "detail": "",
        "samples": [],
    }
    if not source.has_discovery():
        res.update(fault="NO_DISCOVERY", detail="未配置发现规则（封面/详情站）", ok=True)
        return res
    if not template:
        res.update(fault="NO_LIST_URL", detail="base_url / list_url 缺失")
        return res
    t0 = time.time()
    try:
        works = rt.discovery.list_works(source, template, 1)
    except AntiScrapeError as exc:
        res.update(fault="ANTIBOT", detail=str(exc)[:300])
        works = []
    except SourceError as exc:
        res.update(fault=classify_error(exc), detail=str(exc)[:300])
        works = []
    except Exception as exc:  # noqa: BLE001
        res.update(fault="EXCEPTION", detail=f"{type(exc).__name__}: {exc}"[:300])
        works = []
    finally:
        res["elapsed"] = round(time.time() - t0, 1)

    res["items"] = len(works)
    res["samples"] = [{"title": w.title, "url": w.url} for w in works[:3]]

    if works:
        res["ok"] = True
        res["fault"] = "OK"
        return res

    # 0 条：抓快照定性（反爬 / 结构变更 / 空列表）
    if res["fault"]:
        info = snap_html(source, url, rt, "list")
        res["snap_info"] = info
        if not res["fault"] and info.get("antibot"):
            res["fault"] = "ANTIBOT"
            res["detail"] = f"页面含反爬特征：{info['antibot']}"
        return res

    info = snap_html(source, url, rt, "list")
    res["snap_info"] = info
    if save_html and not info.get("snap"):
        res["detail"] += "（快照保存失败）"
    if info.get("antibot"):
        res["fault"] = "ANTIBOT"
        res["detail"] = f"页面含反爬特征：{info['antibot']}"
    elif not info.get("html_len"):
        res["fault"] = "EMPTY_BODY" if not info.get("error") else "REQUEST_ERROR"
        res["detail"] = info.get("error") or "响应为空"
    elif info["html_len"] < 500:
        res["fault"] = "SHORT_BODY"
        res["detail"] = f"响应仅 {info['html_len']} 字节"
    else:
        res["fault"] = "SELECTOR_MISS"
        res["detail"] = f"页面 {info['html_len']} 字节但列表选择器 0 命中（疑似改版/JS 渲染）"
        try:
            html = (ROOT / info["snap"]).read_text(encoding="utf-8")
            res["selector_probe"] = selector_probe(source, html, rt)
        except Exception:  # noqa: BLE001
            pass
    return res


def classify_error(exc: Exception) -> str:
    text = f"{type(exc).__name__}: {exc}".lower()
    if "getaddrinfo" in text or "name or service not known" in text or "nodename" in text \
            or "failed to resolve" in text or "dns" in text:
        return "DNS_ERROR"
    if "timed out" in text or "timeout" in text:
        return "TIMEOUT"
    if "certificate" in text or "ssl" in text and "cert" in text:
        return "TLS_CERT"
    if "connection" in text and ("reset" in text or "aborted" in text or "refused" in text):
        return "CONNECTION_ERROR"
    if "404" in text:
        return "HTTP_404"
    if "403" in text:
        return "HTTP_403"
    return "REQUEST_ERROR"


# --------------------------------------------------------------------------- #
# 阶段：详情 / 搜索 / 正文（内容真实可用性）
# --------------------------------------------------------------------------- #
def _detail_record(detail, work_url: str, elapsed: float) -> dict:
    res: dict = {
        "stage": "detail", "url": work_url, "elapsed": elapsed,
        "ok": bool(detail.title),
        "fault": "" if detail.title else "DETAIL_EMPTY",
        "title": detail.title,
        "chapters": len(detail.chapters or []),
        "cover": bool(detail.cover),
        "summary": bool(detail.summary),
        "first_chapter": (detail.chapters[0].title if detail.chapters else ""),
    }
    if not detail.title:
        res["detail"] = "详情页未解析出标题"
    return res


def fetch_detail_shared(source: SourceConfig, rt: Runtime, work_url: str):
    """取详情，同时返回 record 与 Detail 对象（content 阶段复用，省一次请求）。"""
    rec: dict = {"stage": "detail", "url": work_url, "ok": False, "fault": "", "detail": ""}
    if not work_url:
        rec.update(fault="NO_WORK", detail="列表阶段无可用条目")
        return rec, None
    t0 = time.time()
    try:
        detail = rt.content.fetch_detail(source, work_url)
    except SourceError as exc:
        rec.update(fault=classify_error(exc), detail=str(exc)[:300],
                   elapsed=round(time.time() - t0, 1))
        return rec, None
    except Exception as exc:  # noqa: BLE001
        rec.update(fault="EXCEPTION", detail=f"{type(exc).__name__}: {exc}"[:300],
                   elapsed=round(time.time() - t0, 1))
        return rec, None
    return _detail_record(detail, work_url, round(time.time() - t0, 1)), detail


def audit_detail(source: SourceConfig, rt: Runtime, work_url: str) -> dict:
    return fetch_detail_shared(source, rt, work_url)[0]


# 内容可用性判据（宁可报短，也不要"页面能开但正文空"被算 OK）
_TEXT_MIN_CHARS = 200        # 小说正文最少字符数
_IMAGE_MIN_BYTES = 512       # 漫画单张图最小字节（bytes 探测）
_INLINE_IMAGE_MIN = 2048    # data: 内联图（base64）最小长度


def _probe_media(rt: Runtime, url: str, referer: str = "", max_body: int = 4096,
                 accept: str = "", ua: str = "") -> dict:
    """探一段字节：拿状态码 / content-type / 首块内容，避免整片下载。

    必须显式带 UA + ``Range`` + 图片 Accept：
    - 不带 UA 的请求会被图片 CDN（wnacg 的 qy0.ru）当脚本盗链，直接 403 防盗页；
    - 不带 Range 会整张图下载，巡检 53 个源太贵。
    """
    headers = {
        "Accept": accept or "image/avif,image/webp,image/apng,image/*,*/*;q=0.8",
        "Range": f"bytes=0-{max_body - 1}",
        "User-Agent": ua or (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
            "(KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
        ),
    }
    if referer:
        headers["Referer"] = referer
    try:
        f = rt.http.fetch(url, headers=headers, max_body=max_body)
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": f"{type(exc).__name__}: {exc}"[:160]}
    return {
        "ok": bool(f.ok and 200 <= f.status < 400 and len(f.body) > 0),
        "status": f.status,
        "bytes": len(f.body),
        "content_type": f.content_type,
        "head": f.body[:120].decode("utf-8", "ignore"),
        "error": f.error[:160] if f.error else "",
    }


def audit_content(source: SourceConfig, rt: Runtime, detail) -> dict:
    """正文阶段：小说取一段正文、漫画取图并探首张字节、视频取流并探首块字节。"""
    res: dict = {"stage": "content", "ok": False, "fault": "", "detail": ""}
    ctype = source.content_type
    res["type"] = ctype
    if detail is None:
        res.update(fault="NO_DETAIL", detail="详情阶段失败，无章节可取")
        return res
    chapters = list(detail.chapters or [])
    if not chapters:
        res.update(fault="NO_CHAPTER", detail="详情页无章节")
        return res

    t0 = time.time()
    fault, note = "", ""
    ua = ((source.transports() or {}).get("headers") or {}).get("User-Agent", "")
    for ch in chapters[:2]:  # 第一章失败时再试第二章（部分源首章是 VIP/试读）
        try:
            if ctype == "novel":
                text = rt.content.fetch_chapter(source, ch.url) or ""
                n = len(text.strip())
                res.update(chars=n, chapter=ch.title,
                           sample=text.strip()[:60].replace("\n", " "))
                if n >= _TEXT_MIN_CHARS:
                    res.update(ok=True, fault="", elapsed=round(time.time() - t0, 1))
                    return res
                fault, note = "SHORT_TEXT", f"正文仅 {n} 字符（<{_TEXT_MIN_CHARS}）"
            elif ctype == "comic":
                imgs = rt.content.fetch_comic_pages(
                    source, ch.url, use_cache=False) or []
                res.update(images=len(imgs), chapter=ch.title)
                if not imgs:
                    fault, note = "IMAGE_EMPTY", "章节页未解析出任何图片 URL"
                    continue
                # 首图 404/403 不等于源坏：换前 3 张里任意一张能取到字节就算可用
                # （dm5 的旧章节图常被 CDN 清理，但后面的图是好的）。
                good = False
                probe: dict = {}
                for cand_img in imgs[:3]:
                    if cand_img.startswith("data:"):
                        good = len(cand_img) >= _INLINE_IMAGE_MIN
                        probe = {"ok": good, "inline": True, "bytes": len(cand_img)}
                    else:
                        probe = _probe_media(rt, cand_img, referer=ch.url, ua=ua)
                        good = (probe.get("ok", False)
                                and probe.get("bytes", 0) >= _IMAGE_MIN_BYTES)
                    probe["index"] = imgs.index(cand_img)
                    if good:
                        break
                res.update(image_probe=probe)
                if good:
                    res.update(ok=True, fault="", elapsed=round(time.time() - t0, 1))
                    return res
                fault = "IMAGE_UNREACHABLE"
                note = f"{len(imgs)} 张图解析成功，但首张取不到字节（{res.get('image_probe')}）"
            else:  # video
                url = rt.content.fetch_video_episode(source, ch.url) or ""
                res.update(chapter=ch.title, stream=(url or "")[:160])
                if not url:
                    fault, note = "STREAM_EMPTY", "播放地址为空"
                    continue
                probe = _probe_media(rt, url, referer=ch.url, ua=ua, accept="*/*")
                res.update(stream_probe={k: probe.get(k) for k in
                                         ("ok", "status", "bytes", "content_type", "error")})
                good = probe.get("ok", False)
                # 只有"真媒体"才算可用：m3u8 要 #EXTM3U；直链要 video/* 或容器魔数。
                # 否则像 rouvideo 这种「播放地址 302 到一个 PNG 占位图」会被判成 OK。
                ctype = (probe.get("content_type") or "").lower()
                head = probe.get("head") or ""
                raw_head = head[:64]
                is_m3u8 = ctype.startswith("application/vnd.apple.mpegurl") \
                    or ctype.startswith("application/x-mpegurl") or "#EXTM3U" in head
                if is_m3u8:
                    good = "#EXTM3U" in head
                    res["stream_probe"]["m3u8_header"] = good
                else:
                    magic_ok = (
                        ctype.startswith("video/")
                        or raw_head[:1] in ("\x47", "\x1a")
                        or "ftyp" in raw_head
                        or raw_head.startswith("ID3")
                    )
                    res["stream_probe"]["media_type_ok"] = magic_ok
                    if not magic_ok:
                        res["stream_probe"]["rejected"] = (
                            f"返回 {ctype or '未知类型'}，不是可播放媒体流")
                    good = bool(good and magic_ok and probe.get("bytes", 0) > 1024)
                if good:
                    res.update(ok=True, fault="", elapsed=round(time.time() - t0, 1))
                    return res
                fault = "STREAM_UNREACHABLE"
                note = f"播放地址不可取（{res.get('stream_probe')}）"
        except SourceError as exc:
            fault, note = classify_error(exc), str(exc)[:200]
        except Exception as exc:  # noqa: BLE001
            fault, note = "EXCEPTION", f"{type(exc).__name__}: {exc}"[:200]
    res.update(ok=False, fault=fault or "CONTENT_FAIL", detail=note,
               elapsed=round(time.time() - t0, 1))
    return res


def audit_search(source: SourceConfig, rt: Runtime, keyword: str) -> dict:
    res: dict = {"stage": "search", "keyword": keyword, "ok": False, "fault": "", "results": 0}
    cfg = source.get_search_config() or (source.raw.get("api_endpoints") or {}).get("search") or {}
    if not cfg:
        res.update(fault="NO_SEARCH", detail="未配置搜索", ok=True)
        return res
    try:
        items = rt.search.search_one(source, keyword)
    except SourceError as exc:
        res.update(fault=classify_error(exc), detail=str(exc)[:300])
        return res
    except Exception as exc:  # noqa: BLE001
        res.update(fault="EXCEPTION", detail=f"{type(exc).__name__}: {exc}"[:300])
        return res
    res["results"] = len(items)
    res["ok"] = bool(items)
    res["fault"] = "" if items else "SEARCH_EMPTY"
    res["samples"] = [i.title for i in items[:3]]
    return res


# --------------------------------------------------------------------------- #
# 单源巡检
# --------------------------------------------------------------------------- #
def audit_source(source: SourceConfig, rt: Runtime, stages: list[str],
                 save_html: bool, keyword: str) -> dict:
    rec: dict = {"source_id": source.source_id}
    lst = None
    if "list" in stages:
        lst = audit_list(source, rt, save_html)
        rec.update(lst)
    elif {"detail", "search", "content"} & set(stages):
        # 只为取样本 URL，跑一次轻量列表
        rec.update(audit_list(source, rt, False))
        lst = rec
    detail_obj = None
    samples = (lst.get("samples") or []) if lst else []
    if "detail" in stages or "content" in stages:
        work_url = samples[0].get("url", "") if samples else ""
        det_rec, detail_obj = fetch_detail_shared(source, rt, work_url)
        rec["detail_stage"] = det_rec
    if "content" in stages:
        content_rec = audit_content(source, rt, detail_obj)
        # 单条内容坏 ≠ 源坏：视频站普遍存在「个别条目已从 CDN 删除」，
        # 漫画站也有「故事贴/图集」这类零图条目。首个样本内容不可用时换下一个
        # 样本再判，最多试 3 个；命中即停，并在报告里写明用的是第几个样本。
        tried = 1
        content_rec["samples_tried"] = tried
        for cand in samples[1:3]:
            if content_rec.get("ok") or content_rec.get("fault") == "NO_WORK":
                break
            det2, det2_obj = fetch_detail_shared(source, rt, cand.get("url", ""))
            tried += 1
            content_rec = audit_content(source, rt, det2_obj)
            content_rec["samples_tried"] = tried
            rec["detail_stage"] = det2  # 与最终判定的样本保持一致
        rec["content_stage"] = content_rec
    if "search" in stages:
        # 关键词策略：显式 --keyword 优先；否则用该源首个作品标题的前 4 个字。
        # 用完整长标题做关键词会让站内搜索真返回 0 条（视频站标题是长句），
        # 判成 SEARCH_EMPTY 是假失败；4 字片段既保证命中率又足够区分。
        if keyword:
            kw = keyword
        else:
            kw = (lst.get("samples") or [{}])[0].get("title", "") if lst else ""
            kw = kw[:4]
        kw = (kw or "test")[:24]
        rec["search_stage"] = audit_search(source, rt, kw)
    if "content" in stages:
        cs = rec.get("content_stage") or {}
        if not cs.get("ok"):  # 列表/详情能开但正文/图/流不行 = 这源不可用
            rec["ok"] = False
            rec["fault"] = rec.get("fault") or cs.get("fault") or "CONTENT_FAIL"
            rec["detail"] = f"内容阶段：{cs.get('detail') or cs.get('fault')}"
    return rec


# --------------------------------------------------------------------------- #
# 报告
# --------------------------------------------------------------------------- #
def write_report(records: list[dict], started: str) -> Path:
    REPORTS.mkdir(parents=True, exist_ok=True)
    path = REPORTS / f"audit-{started}.json"
    path.write_text(json.dumps(records, ensure_ascii=False, indent=1), encoding="utf-8")

    lines = [
        f"# 源巡检 {started}",
        "",
        f"共 {len(records)} 源；OK {sum(1 for r in records if r.get('ok'))}；"
        f"故障 {sum(1 for r in records if not r.get('ok'))}",
        "",
        "| 源 | 类型 | 状态 | 条目 | 耗时s | 说明 |",
        "| --- | --- | --- | --- | --- | --- |",
    ]
    for r in sorted(records, key=lambda x: (x.get("ok", False), x.get("source_id", ""))):
        state = "OK" if r.get("ok") else (r.get("fault") or "FAIL")
        note = (r.get("detail") or "").replace("|", "/").replace("\n", " ")[:120]
        det = r.get("detail_stage") or {}
        if det:
            state += f" / detail:{'OK' if det.get('ok') else det.get('fault') or 'FAIL'}"
            if det.get("title"):
                note = f"{note} ｜ 详情：{det['title']} 章节 {det.get('chapters')}"
        sr = r.get("search_stage") or {}
        if sr:
            state += f" / search:{'OK' if sr.get('ok') else sr.get('fault') or 'FAIL'}"
        cs = r.get("content_stage") or {}
        if cs:
            state += f" / content:{'OK' if cs.get('ok') else cs.get('fault') or 'FAIL'}"
            tried = cs.get("samples_tried") or 1
            if cs.get("ok"):
                if cs.get("type") == "novel":
                    note += f" ｜ 正文 {cs.get('chars')} 字"
                elif cs.get("type") == "comic":
                    note += f" ｜ 图 {cs.get('images')} 张"
                else:
                    note += f" ｜ 流 {str(cs.get('stream') or '')[:48]}"
                if tried > 1:
                    note += f"（第 {tried} 个样本可用，前 {tried - 1} 个内容不可用）"
            elif cs.get("detail"):
                note += f" ｜ 内容：{cs.get('detail')}（试了 {tried} 个样本）"
        lines.append(
            f"| {r.get('source_id')} | {r.get('type','')} | {state} | {r.get('items','')} | "
            f"{r.get('elapsed','')} | {note} |"
        )

    # 内容阶段按类型汇总（小说看正文、漫画看图、视频看流）
    by_type: dict[str, list[dict]] = {}
    for r in records:
        cs = r.get("content_stage") or {}
        if cs:
            by_type.setdefault(cs.get("type") or "?", []).append(r)
    if by_type:
        lines += ["", "## 内容可用性（按类型）", "",
                  "| 类型 | 源数 | 内容 OK | 故障 | 关键指标 |",
                  "| --- | --- | --- | --- | --- |"]
        for t, rows in sorted(by_type.items()):
            ok_rows = [r for r in rows if (r.get("content_stage") or {}).get("ok")]
            bad = [r["source_id"] for r in rows if r not in ok_rows]
            if t == "novel":
                chars = [r["content_stage"].get("chars") or 0 for r in ok_rows]
                metric = f"正文最少 {min(chars)} 字" if chars else "—"
            elif t == "comic":
                imgs = [r["content_stage"].get("images") or 0 for r in ok_rows]
                metric = f"单章最少 {min(imgs)} 张图" if imgs else "—"
            else:
                metric = f"{len(ok_rows)} 个源拿到可播放流首块"
            lines.append(f"| {t} | {len(rows)} | {len(ok_rows)} | "
                         f"{','.join(bad) if bad else '—'} | {metric} |")
    md = REPORTS / f"audit-{started}.md"
    md.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--ids", default="", help="逗号分隔 source_id；缺省配合 --all")
    ap.add_argument("--all", action="store_true")
    ap.add_argument("--stage", default="list", help="list,detail,search")
    ap.add_argument("--threads", type=int, default=5)
    ap.add_argument("--timeout", type=float, default=12.0)
    ap.add_argument("--retries", type=int, default=1)
    ap.add_argument("--keyword", default="")
    ap.add_argument("--proxy", default="", help="显式代理（如 http://127.0.0.1:65532）；空=框架自动")
    ap.add_argument("--direct", action="store_true", help="强制直连（屏蔽系统代理）")
    ap.add_argument("--save-html", action="store_true", default=True)
    ap.add_argument("--only-broken", default="", help="从上一份报告里取故障源复检")
    args = ap.parse_args()

    ids = [i for i in args.ids.split(",") if i.strip()]
    if args.only_broken:
        prev = json.loads(Path(args.only_broken).read_text(encoding="utf-8"))
        ids = [r["source_id"] for r in prev if not r.get("ok")] or ids
        log(f"[info] 复检 {len(ids)} 个故障源")
    if not ids and not args.all:
        ap.error("需要 --ids 或 --all")

    stages = [s.strip() for s in args.stage.split(",") if s.strip()]
    sources = load_sources(ids or None)
    if not sources:
        log("[warn] 没有可巡检的源")
        return 2
    rt = Runtime(args.timeout, args.retries, proxy=args.proxy or None)
    if args.direct:
        rt.http.defaults.proxy = None
        rt.http._system_proxy_enabled = False  # 隔离本机系统代理
    started = time.strftime("%Y%m%d-%H%M%S")
    log(f"[info] 巡检 {len(sources)} 源，阶段 {stages}，线程 {args.threads}")

    records: list[dict] = []
    t0 = time.time()
    with ThreadPoolExecutor(max_workers=max(1, args.threads)) as pool:
        futures = {
            pool.submit(audit_source, s, rt, stages, args.save_html, args.keyword): s
            for s in sources
        }
        for fut in as_completed(futures):
            src = futures[fut]
            try:
                rec = fut.result()
            except Exception:  # noqa: BLE001
                rec = {
                    "source_id": src.source_id,
                    "type": src.content_type,
                    "ok": False,
                    "fault": "AUDIT_CRASH",
                    "detail": traceback.format_exc(limit=3)[-300:],
                }
            records.append(rec)
            state = "OK  " if rec.get("ok") else "FAIL"
            log(f"  [{state}] {rec['source_id']:<14} items={rec.get('items', 0):<4} "
                f"{rec.get('fault', ''):<15} {(rec.get('detail') or '')[:80]}")

    path = write_report(records, started)
    ok = sum(1 for r in records if r.get("ok"))
    log(f"[done] {ok}/{len(records)} 正常，耗时 {time.time() - t0:.0f}s → {path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
