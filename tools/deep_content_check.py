# -*- coding: utf-8 -*-
"""深度内容抽检：确认"内容真能打开"，而不只是"页面能开"。

与 ``tools/source_audit.py --stage content`` 的分工：

- 巡检（content 阶段）：全量、单点，回答"这个源还能不能用"；
- 本工具：抽样、多点，回答"用户点开以后看到的东西对不对"。

三类内容各自的硬判据：

- 小说：连续取 N 章，每章正文字符数 ≥ 阈值，并检查中文/字母占比（防"登录后可见"
  这类占位文案被算成正文）；
- 漫画：取某章图片列表，按**图片格式魔数**校验字节（RIFF/WEBP、JPEG、PNG、GIF、
  AVIF），防止"返回 200 但其实是防盗图/占位图"；
- 视频：解析 HLS —— 若为主播放列表则下钻第一个子列表，再取**首个分片**并校验
  分片魔数（TS 0x47 / fMP4 `ftyp` / WebVTT），或对 mp4 直接校验 `ftyp`。

用法::

    python tools/deep_content_check.py --all --proxy http://127.0.0.1:65532
    python tools/deep_content_check.py --ids 69tv,wnacg,bookstack --chapters 3
    python tools/deep_content_check.py --type comic --all --json reports/deep.json
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import time
from urllib.parse import urljoin
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from tools.source_audit import Runtime, list_template, load_sources, log  # noqa: E402

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36")

IMAGE_MAGIC = (
    (b"\xff\xd8\xff", "jpeg"),
    (b"\x89PNG", "png"),
    (b"GIF8", "gif"),
    (b"RIFF", "webp"),
    (b"BM", "bmp"),
)

TEXT_MIN_CHARS = 200


def _magic_image(body: bytes) -> str:
    for magic, name in IMAGE_MAGIC:
        if body.startswith(magic):
            return name
    if len(body) > 12 and body[4:12] in (b"ftypavif", b"ftypavis"):
        return "avif"
    return ""


def _magic_video(body: bytes) -> str:
    if body[:1] == b"\x47":
        return "ts"
    if len(body) > 12 and body[4:8] == b"ftyp":
        return "mp4"
    head = body[:64].lstrip().upper()
    if head.startswith(b"#EXTM3U") or head.startswith(b"WEBVTT"):
        return "text"
    if body[:4] == b"\x1a\x45\xdf\xa3":
        return "mkv"
    return ""


def _get(rt: Runtime, url: str, referer: str = "", max_body: int = 65536,
         accept: str = "*/*") -> dict:
    headers = {"User-Agent": UA, "Accept": accept, "Range": f"bytes=0-{max_body - 1}"}
    if referer:
        headers["Referer"] = referer
    try:
        f = rt.http.fetch(url, headers=headers, max_body=max_body)
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": f"{type(exc).__name__}: {exc}"[:160]}
    return {"ok": bool(f.ok), "status": f.status, "body": f.body,
            "ctype": f.content_type, "error": f.error[:160] if f.error else ""}


def _text_of(rt: Runtime, url: str, referer: str = "") -> str:
    try:
        return rt.http.get_text(url, headers={"User-Agent": UA, "Referer": referer or url}) or ""
    except Exception:  # noqa: BLE001
        return ""


def _cjk_ratio(text: str) -> float:
    if not text:
        return 0.0
    good = sum(1 for c in text if "\u4e00" <= c <= "\u9fff" or c.isascii() and c.isalpha())
    return good / len(text)


# --------------------------------------------------------------------------- #
# 三类内容的深度检查
# --------------------------------------------------------------------------- #
def check_novel(rt: Runtime, source, detail, chapters: int) -> dict:
    res: dict = {"type": "novel", "ok": False, "chapters": []}
    urls = [c.url for c in (detail.chapters or [])][:max(1, chapters)]
    if not urls:
        res["error"] = "详情无章节"
        return res
    for url in urls:
        try:
            text = rt.content.fetch_chapter(source, url) or ""
        except Exception as exc:  # noqa: BLE001
            res["chapters"].append({"url": url, "error": f"{type(exc).__name__}: {exc}"[:120]})
            continue
        n = len(text.strip())
        res["chapters"].append({
            "url": url, "chars": n, "cjk_ratio": round(_cjk_ratio(text), 2),
            "sample": text.strip()[:40].replace("\n", " "),
            "ok": n >= TEXT_MIN_CHARS and _cjk_ratio(text) >= 0.5,
        })
    ok_list = [c for c in res["chapters"] if c.get("ok")]
    res["ok"] = bool(ok_list) and len(ok_list) == len(res["chapters"])
    res["min_chars"] = min((c.get("chars") or 0) for c in res["chapters"])
    return res


def check_comic(rt: Runtime, source, detail, chapters: int) -> dict:
    res: dict = {"type": "comic", "ok": False, "chapters": []}
    urls = [c.url for c in (detail.chapters or [])][:max(1, chapters)]
    if not urls:
        res["error"] = "详情无章节"
        return res
    for url in urls:
        try:
            imgs = rt.content.fetch_comic_pages(source, url, use_cache=False) or []
        except Exception as exc:  # noqa: BLE001
            res["chapters"].append({"url": url, "error": f"{type(exc).__name__}: {exc}"[:120]})
            continue
        entry = {"url": url, "images": len(imgs), "formats": [], "ok": False}
        sample = imgs[:2] if imgs else []
        formats = []
        for u in sample:
            if u.startswith("data:"):
                formats.append("inline:" + u[5:u.find(";")])
                entry["inline"] = True
                continue
            probe = _get(rt, u, referer=url, max_body=32768,
                         accept="image/avif,image/webp,image/*,*/*;q=0.8")
            fmt = _magic_image(probe.get("body") or b"") if probe.get("ok") else ""
            formats.append(f"{probe.get('status')}:{fmt or 'unknown'}")
        entry["formats"] = formats
        entry["ok"] = bool(imgs) and all(
            not f.endswith("unknown") and not f.startswith(("4", "5")) for f in formats)
        res["chapters"].append(entry)
    res["ok"] = bool(res["chapters"]) and all(c.get("ok") for c in res["chapters"])
    return res


def _resolve(base: str, ref: str) -> str:
    """按 RFC 3986 解析播放列表里的相对/绝对路径（手拼 base 会把 /a/b + /a/b/x 叠成 /a/b//a/b/x）。"""
    return urljoin(base, ref.strip())


def _hls_first_segment(rt: Runtime, playlist_url: str, referer: str,
                       body: str = "") -> dict:
    """主列表 → 子列表 → 首个分片；返回分片探测结果。

    关键：HLS 分片常是 **AES-128 加密**（`#EXT-X-KEY:METHOD=AES-128,URI="…"`），
    此时分片字节是密文，按 TS 同步字节 0x47 / `ftyp` 校验必然判错。所以加密流
    改为校验「分片可取 + 密钥可取」，明文流才校验容器魔数。

    body 可由调用方预先取好（播放地址本身就是播放列表时，避免重复下载）。
    """
    if not body:
        body = _text_of(rt, playlist_url, referer)
    info: dict = {"playlist": playlist_url}
    if not body.lstrip().startswith("#EXTM3U"):
        info["error"] = "播放列表首行不是 #EXTM3U"
        return info
    info["master"] = "#EXT-X-STREAM-INF" in body
    seg_url = playlist_url
    if info["master"]:
        variants = [ln.strip() for ln in body.splitlines()
                    if ln.strip() and not ln.startswith("#")]
        if not variants:
            info["error"] = "主列表无子列表行"
            return info
        child = _resolve(playlist_url, variants[0])
        info["variant"] = child
        seg_url = child
        body = _text_of(rt, child, playlist_url)
        if not body.lstrip().startswith("#EXTM3U"):
            info["error"] = "子列表首行不是 #EXTM3U"
            return info
    segs = [ln.strip() for ln in body.splitlines() if ln.strip() and not ln.startswith("#")]
    if not segs:
        info["error"] = "播放列表内无分片行"
        return info
    first = _resolve(seg_url, segs[0])
    info["segment"] = first
    key_uri = ""
    key_line = next((ln for ln in body.splitlines() if ln.startswith("#EXT-X-KEY")), "")
    if "METHOD=AES-128" in key_line.upper() or "METHOD=AES-128" in key_line:
        m = re.search(r'URI="([^"]+)"', key_line)
        if m:
            key_uri = _resolve(seg_url, m.group(1))
            info["key_uri"] = key_uri
    info["encrypted"] = bool(key_uri)

    # 分片/密钥的 Referer 用**页面地址**（浏览器的真实行为）：部分 CDN
    # （kanav 的 11yun）对「自己当 Referer」的请求直接 403 防盗链。
    page_ref = referer or seg_url
    probe = _get(rt, first, referer=page_ref, max_body=65536)
    info.update(status=probe.get("status"), bytes=len(probe.get("body") or b""),
                magic=_magic_video(probe.get("body") or b""),
                error=probe.get("error", ""))
    reachable = bool(probe.get("ok")) and 200 <= (probe.get("status") or 0) < 300 \
        and (info["bytes"] or 0) > 1024
    if info["encrypted"]:
        kp = _get(rt, key_uri, referer=page_ref, max_body=64)
        info["key_status"] = kp.get("status")
        info["key_bytes"] = len(kp.get("body") or b"")
        info["ok"] = reachable and 200 <= (info["key_status"] or 0) < 300
        if not info["ok"] and not info["error"]:
            info["error"] = ("AES-128 流取不到密钥"
                             f"（分片 {info.get('status')}，密钥 {info.get('key_status')}）")
    else:
        info["ok"] = reachable and bool(info["magic"])
        if not info["ok"] and not info["error"]:
            if not reachable:
                info["error"] = f"首分片不可取（HTTP {info.get('status')}）"
            else:
                info["error"] = ("首分片不是可识别的媒体容器"
                                 "（疑似返回占位图/HTML，不是真正的视频分片）")
    return info


def _m3u8_from_body(body_text: str) -> str:
    m = re.search(r"https?://[^\s\"'\\]+\.m3u8[^\s\"'\\]*", body_text or "")
    return m.group(0) if m else ""


def check_video(rt: Runtime, source, detail, chapters: int) -> dict:
    """播放地址先探一次，按**内容**分流（不看 URL 猜）：

    - 首行 `#EXTM3U` → 按 HLS 解析（主列表下钻 → 分片 → 加密则校密钥）；
    - 首字符 `{`/`[` → JSON 接口，从中取 m3u8 再走 HLS；
    - 其它 → 直链媒体，校验字节与容器魔数。
    """
    res: dict = {"type": "video", "ok": False, "episodes": []}
    urls = [c.url for c in (detail.chapters or [])][:max(1, chapters)]
    if not urls:
        res["error"] = "详情无章节"
        return res
    for url in urls:
        try:
            stream = rt.content.fetch_video_episode(source, url) or ""
        except Exception as exc:  # noqa: BLE001
            res["episodes"].append({"url": url, "error": f"{type(exc).__name__}: {exc}"[:120]})
            continue
        entry = {"url": url, "stream": stream[:160], "ok": False}
        if not stream:
            entry["error"] = "无播放地址"
            res["episodes"].append(entry)
            continue
        head = _get(rt, stream, referer=url, max_body=65536)
        raw = head.get("body") or b""
        text = raw.decode("utf-8", "ignore")
        if text.lstrip().startswith("#EXTM3U"):
            entry.update(_hls_first_segment(rt, stream, url, body=text))
        elif text.lstrip()[:1] in ("{", "["):
            real = _m3u8_from_body(text)
            entry["resolved_from_api"] = real[:160]
            if real:
                entry.update(_hls_first_segment(rt, real, url))
            else:
                entry["error"] = "JSON 接口里没找到 m3u8"
        else:
            entry.update(status=head.get("status"), bytes=len(raw),
                         magic=_magic_video(raw), error=head.get("error", ""))
            entry["ok"] = (bool(head.get("ok")) and (entry["bytes"] or 0) > 1024
                           and bool(entry["magic"]))
            if not entry["ok"] and not entry["error"]:
                if not 200 <= (entry.get("status") or 0) < 300:
                    entry["error"] = f"播放地址不可取（HTTP {entry.get('status')}）"
                else:
                    entry["error"] = ("播放地址返回的不是媒体（没有 TS/ftyp/ID3 魔数，"
                                      "疑似占位图或 HTML）")
        res["episodes"].append(entry)
    res["ok"] = bool(res["episodes"]) and all(e.get("ok") for e in res["episodes"])
    return res


# --------------------------------------------------------------------------- #
def run_one(rt: Runtime, source, chapters: int, save_html: bool) -> dict:
    rec: dict = {"source_id": source.source_id, "type": source.content_type, "ok": False}
    try:
        works = rt.discovery.list_works(source, list_template(source), 1)
    except Exception as exc:  # noqa: BLE001
        rec.update(error=f"列表失败 {type(exc).__name__}: {exc}"[:160])
        return rec
    if not works:
        rec["error"] = "列表 0 条"
        return rec
    # 单条内容坏 ≠ 源坏：漫画站的「图集/故事贴」、视频站的死链条目都很常见。
    # 首个样本内容不合格时换下一个作品（最多 3 个），命中即停。
    last: dict = {}
    for idx, work in enumerate(works[:3], start=1):
        rec = {"source_id": source.source_id, "type": source.content_type, "ok": False,
               "work": {"title": work.title, "url": work.url}, "sample_index": idx}
        try:
            detail = rt.content.fetch_detail(source, work.url)
        except Exception as exc:  # noqa: BLE001
            rec.update(error=f"详情失败 {type(exc).__name__}: {exc}"[:160])
            last = rec
            continue
        rec["chapters"] = len(detail.chapters or [])
        if source.content_type == "novel":
            rec["check"] = check_novel(rt, source, detail, chapters)
        elif source.content_type == "comic":
            rec["check"] = check_comic(rt, source, detail, chapters)
        else:
            rec["check"] = check_video(rt, source, detail, chapters)
        rec["ok"] = bool(rec["check"].get("ok"))
        last = rec
        if rec["ok"]:
            break
    return last


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--ids", default="")
    ap.add_argument("--all", action="store_true")
    ap.add_argument("--type", default="", help="novel|comic|video，空=全部")
    ap.add_argument("--chapters", type=int, default=2, help="每源抽几章/几集")
    ap.add_argument("--timeout", type=float, default=60.0)
    ap.add_argument("--proxy", default="")
    ap.add_argument("--json", default="")
    args = ap.parse_args()

    ids = [i.strip() for i in args.ids.split(",") if i.strip()] or None
    sources = load_sources(ids)
    if args.type:
        sources = [s for s in sources if s.content_type == args.type]
    rt = Runtime(args.timeout, 1, proxy=args.proxy or None)

    started = time.strftime("%Y%m%d-%H%M%S")
    log(f"[info] 深度内容抽检 {len(sources)} 源，每源 {args.chapters} 章/集")
    records = []
    for src in sources:
        t0 = time.time()
        rec = run_one(rt, src, args.chapters, False)
        rec["elapsed"] = round(time.time() - t0, 1)
        records.append(rec)
        log(("[OK  ] " if rec.get("ok") else "[FAIL] ")
            + f"{rec['source_id']:<14}{rec.get('type',''):<7}{rec.get('elapsed')}s "
            + (rec.get("error") or ""))
        if not rec.get("ok"):
            detail = rec.get("check") or {}
            if detail.get("chapters") or detail.get("episodes"):
                log("        " + json.dumps(
                    detail.get("chapters") or detail.get("episodes"),
                    ensure_ascii=False)[:300])
    ok = sum(1 for r in records if r.get("ok"))
    log(f"[done] {ok}/{len(records)} 内容深度可用")
    if args.json:
        Path(args.json).write_text(json.dumps(records, ensure_ascii=False, indent=1),
                                   encoding="utf-8")
        log(f"        → {args.json}")
    rt.http.close()
    return 0 if ok == len(records) else 1


if __name__ == "__main__":
    sys.exit(main())
