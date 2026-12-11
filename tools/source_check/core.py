"""源检测执行器（tools/source_check）。

设计目标：把「检测一个源能不能真的用」这件事固化下来，后续再检直接跑，
不用重新写探针；每个源一个登记文件，改哪个源就改哪个文件。

三层阶段
    list     列表：发现页 → 条目 URL（能开）
    content  内容层：小说出正文 / 漫画出图片字节 / 视频出可播流（能用）
    deep     深抽检：多章正文 CJK 占比、逐图魔数、HLS 主→子→首分片（能看能播）

复用 `tools/source_audit.py`（list/content 阶段）与
`tools/deep_content_check.py`（deep 阶段）的既有实现，这里只负责：
登记表加载 → 按源参数执行 → 结果判定（OK / WARN / FAIL）→ 汇总报告。
"""

from __future__ import annotations

import importlib
import json
import pkgutil
import sys
import threading
import time
import traceback
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Any, Iterable

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from tools.deep_content_check import run_one as deep_run_one  # noqa: E402
from tools.source_audit import (  # noqa: E402
    Runtime,
    audit_content,
    audit_list,
    fetch_detail_shared,
    load_sources,
    log,
)

PKG = __name__.rsplit(".", 1)[0]  # tools.source_check
SOURCES_PKG = f"{PKG}.sources"
TYPES = ("novel", "comic", "video")
REPORTS_DIR = REPO_ROOT / "reports" / "source_check"

STAGES = ("list", "content", "deep")

# 未写 expect 时用的默认参数（与巡检工具口径一致）
DEFAULT_EXPECT: dict[str, Any] = {
    "chapters": 2,   # deep 阶段抽几章/几集
    "samples": 3,    # content 阶段最多换几个样本（单条坏 ≠ 源坏）
    "min_chars": 200,
}

_print_lock = threading.Lock()


def _say(msg: str) -> None:
    with _print_lock:
        print(msg, flush=True)


# --------------------------------------------------------------------------- #
# 登记表
# --------------------------------------------------------------------------- #
def iter_modules() -> Iterable[Any]:
    """遍历 tools/source_check/sources/<type>/<id>.py 的登记模块。"""
    root = importlib.import_module(SOURCES_PKG)
    for info in pkgutil.iter_modules(root.__path__):
        if info.ispkg and info.name in TYPES:
            sub = importlib.import_module(f"{SOURCES_PKG}.{info.name}")
            for mod in pkgutil.iter_modules(sub.__path__):
                if mod.name.startswith("_"):
                    continue
                yield importlib.import_module(f"{SOURCES_PKG}.{info.name}.{mod.name}")


def registry() -> dict[str, dict]:
    """{source_id: spec}；spec 已合并默认参数。"""
    reg: dict[str, dict] = {}
    for mod in iter_modules():
        spec = dict(getattr(mod, "SOURCE", {}) or {})
        sid = str(spec.get("id") or "").strip()
        if not sid:
            continue
        spec["id"] = sid
        spec["expect"] = {**DEFAULT_EXPECT, **(spec.get("expect") or {})}
        spec.setdefault("type", "")
        spec.setdefault("baseline", "")
        spec.setdefault("quirks", ())
        spec.setdefault("known_issues", ())
        spec["module"] = mod.__name__
        reg[sid] = spec
    return reg


def _spec_text(spec: dict) -> str:
    return json.dumps(spec, ensure_ascii=False, default=str).lower()


def _record_reason(record: dict) -> str:
    """从结果里挖出最能说明问题的一句话（content / deep / list 三种结构都能挖）。"""
    for key in ("detail", "error"):
        if record.get(key):
            return str(record[key])
    chk = record.get("check") or {}
    if chk.get("error"):
        return str(chk["error"])
    for key in ("episodes", "chapters"):
        for item in chk.get(key) or ():
            for f in ("error", "reason"):
                if isinstance(item, dict) and item.get(f):
                    return str(item[f])
    return ""


def judge(record: dict, spec: dict) -> tuple[str, str]:
    """OK / WARN / FAIL。

    WARN = 本次失败命中该源登记的「已知站点侧问题」——不是本地能修的东西，
    但仍要出现在报告里（不能当 OK 掩盖掉）。
    """
    if record.get("ok"):
        return "OK", ""
    blob = _spec_text(record)
    for issue in spec.get("known_issues") or ():
        needles = issue.get("contains")
        if isinstance(needles, str):
            needles = [needles]
        for needle in needles or ():
            needle = str(needle).lower()
            if needle and needle in blob:
                return "WARN", str(issue.get("reason") or needle)
    reason = _record_reason(record)
    if not reason:
        reason = record.get("fault") or "未知失败"
    return "FAIL", reason[:200]


# --------------------------------------------------------------------------- #
# 三个阶段
# --------------------------------------------------------------------------- #
def stage_list(source, rt: Runtime, spec: dict, save_html: bool = False) -> dict:
    rec = audit_list(source, rt, save_html)
    rec["stage"] = "list"
    return rec


def stage_content(source, rt: Runtime, spec: dict) -> dict:
    """内容层：先取列表样本，再逐个样本判内容；坏一条换下一条。"""
    expect = spec["expect"]
    lst = audit_list(source, rt, False)
    samples = lst.get("samples") or []
    if not samples:
        return {
            "stage": "content", "ok": False,
            "fault": lst.get("fault") or "NO_WORK",
            "detail": f"列表无样本：{lst.get('detail') or lst.get('fault') or ''}"[:160],
            "samples_tried": 0,
        }
    tried = 0
    rec: dict = {"stage": "content", "ok": False, "fault": "NO_WORK", "detail": ""}
    for cand in samples[: max(1, int(expect["samples"]))]:
        det_rec, detail_obj = fetch_detail_shared(source, rt, cand.get("url", ""))
        tried += 1
        rec = audit_content(source, rt, detail_obj)
        rec["stage"] = "content"
        rec["samples_tried"] = tried
        rec["sample_title"] = cand.get("title", "")
        if rec.get("ok") or rec.get("fault") == "NO_WORK":
            break
    return rec


def stage_deep(source, rt: Runtime, spec: dict, save_html: bool = False) -> dict:
    rec = deep_run_one(rt, source, int(spec["expect"]["chapters"]), save_html)
    rec["stage"] = "deep"
    return rec


RUNNERS = {"list": stage_list, "content": stage_content, "deep": stage_deep}


# --------------------------------------------------------------------------- #
# 执行
# --------------------------------------------------------------------------- #
def pick_sources(reg: dict[str, dict], ids: list[str] | None, types: list[str] | None) -> list[str]:
    """按登记表筛源；登记之外的源给提示（新增源要先建登记文件）。"""
    all_ids = [s.source_id for s in load_sources(None)]
    chosen = list(ids) if ids else all_ids
    if types:
        chosen = [i for i in chosen if (reg.get(i, {}).get("type") in types)]
    unknown = [i for i in chosen if i not in reg]
    if unknown:
        log(f"[warn] 未登记（先建 tools/source_check/sources/<type>/<id>.py）：{', '.join(unknown)}")
    return [i for i in chosen if i in reg]


def check_one(source_id: str, source, spec: dict, stages: list[str],
              rt: Runtime, save_html: bool = False) -> dict:
    rec: dict = {"source_id": source_id, "type": spec.get("type") or source.content_type,
                 "name": source.source_name, "stages": {}}
    t0 = time.time()
    for stage in stages:
        runner = RUNNERS[stage]
        try:
            st = runner(source, rt, spec, save_html) if stage != "content" else runner(source, rt, spec)
        except Exception as exc:  # noqa: BLE001 —— 单阶段异常不拖垮整源
            st = {"stage": stage, "ok": False, "fault": "EXCEPTION",
                  "detail": f"{type(exc).__name__}: {exc}"[:200],
                  "traceback": traceback.format_exc(limit=3)}
        verdict, reason = judge(st, spec)
        st["verdict"] = verdict
        st["verdict_reason"] = reason
        rec["stages"][stage] = st
        if stage == "list":
            rec["diagnostic"] = {"list": st}
        if verdict == "FAIL":
            rec.update(ok=False, fault=st.get("fault") or "FAIL", detail=reason)
            break  # 前置阶段挂了，后面的阶段没有意义
    if "ok" not in rec:
        rec.update(ok=True, fault="", detail="")
    # 汇总：任一阶段 FAIL → FAIL；否则有 WARN → WARN；否则 OK
    verdicts = [s.get("verdict") for s in rec["stages"].values()]
    rec["verdict"] = ("FAIL" if "FAIL" in verdicts
                      else "WARN" if "WARN" in verdicts else "OK")
    if rec["verdict"] == "WARN" and not rec.get("detail"):
        rec["detail"] = next((s.get("verdict_reason") for s in rec["stages"].values()
                              if s.get("verdict") == "WARN"), "")
    rec["elapsed"] = round(time.time() - t0, 1)
    return rec


def run(ids: list[str] | None = None, types: list[str] | None = None,
        stages: list[str] | None = None, proxy: str | None = None,
        timeout: float = 75.0, retries: int = 1, threads: int = 1,
        save_html: bool = False, quiet: bool = False) -> list[dict]:
    stages = stages or ["content"]
    reg = registry()
    chosen = pick_sources(reg, ids, types)
    if not chosen:
        log("[warn] 没有可检的源")
        return []
    by_id = {s.source_id: s for s in load_sources(chosen)}
    rt = Runtime(timeout, retries, proxy=proxy)
    started = time.strftime("%Y%m%d-%H%M%S")
    if not quiet:
        log(f"[info] 源检测 {len(chosen)} 个，阶段 {'+'.join(stages)}，"
            f"线程 {threads}，代理 {proxy or '（未指定）'}")

    records: list[dict] = []
    lock = threading.Lock()

    def work(sid: str) -> dict:
        return check_one(sid, by_id[sid], reg[sid], stages, rt, save_html)

    if threads <= 1:
        for sid in chosen:
            rec = work(sid)
            records.append(rec)
            if not quiet:
                _say(_fmt_line(rec))
    else:
        with ThreadPoolExecutor(max_workers=threads) as pool:
            futs = {pool.submit(work, sid): sid for sid in chosen}
            for fut in as_completed(futs):
                rec = fut.result()
                with lock:
                    records.append(rec)
                if not quiet:
                    _say(_fmt_line(rec))

    order = {sid: i for i, sid in enumerate(chosen)}
    records.sort(key=lambda r: order.get(r["source_id"], 999))

    ok = sum(1 for r in records if r["verdict"] == "OK")
    warn = sum(1 for r in records if r["verdict"] == "WARN")
    bad = sum(1 for r in records if r["verdict"] == "FAIL")
    if not quiet:
        log(f"[done] {ok}/{len(records)} 通过，{warn} 已知站点侧，{bad} 失败"
            f" → {started}")
    out = REPORTS_DIR / f"check-{started}.json"
    REPORTS_DIR.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps({"started": started, "stages": stages,
                               "records": records}, ensure_ascii=False, indent=1),
                   encoding="utf-8")
    write_markdown(records, started, stages)
    rt.http.close()
    return records


def _evidence(rec: dict) -> str:
    """把一次检测的关键数字提成一句话（正文多少字 / 多少张图 / 流状态码）。"""
    for st in rec["stages"].values():
        stage = st.get("stage")
        if stage == "content":
            if st.get("chars"):
                return f"正文 {st['chars']} 字"
            if st.get("images"):
                probe = st.get("image_probe") or {}
                fmt = (probe.get("content_type") or "").replace("image/", "")
                status = probe.get("status")
                bits = f"{st['images']} 张图"
                if status:
                    bits += f"，首图 {status}"
                if fmt:
                    bits += f" {fmt}"
                return bits
            probe = st.get("stream_probe") or {}
            if probe:
                ctype = probe.get("content_type") or ""
                if probe.get("m3u8_header"):
                    return f"m3u8 {probe.get('status')}（含 #EXTM3U）"
                return f"媒体 {probe.get('status')} {ctype}".strip()
            if st.get("stream"):
                return f"流 {str(st['stream'])[:60]}"
        elif stage == "deep":
            chk = st.get("check") or {}
            kind = chk.get("type")
            if kind == "novel":
                chars = [(c.get("chars") or 0) for c in chk.get("chapters") or []]
                if chars:
                    return f"{len(chars)} 章，最少 {min(chars)} 字"
            elif kind == "comic":
                imgs = sum(c.get("images") or 0 for c in chk.get("chapters") or [])
                if imgs:
                    return f"{imgs} 张图（已验字节）"
            else:
                eps = chk.get("episodes") or []
                if eps:
                    e = eps[0]
                    if e.get("encrypted"):
                        return f"AES-128 分片 {e.get('status')} + 密钥 {e.get('key_status')}"
                    return f"首分片 {e.get('status')} {e.get('magic') or ''}".strip()
        elif stage == "list":
            if st.get("items") is not None:
                return f"列表 {st.get('items')} 条"
    return ""


def _fmt_line(rec: dict) -> str:
    tag = {"OK": "[OK  ]", "WARN": "[WARN]", "FAIL": "[FAIL]"}.get(rec["verdict"], "[????]")
    detail = _evidence(rec)
    for st in rec["stages"].values():
        if st.get("verdict") in ("FAIL", "WARN") and st.get("verdict_reason"):
            detail = st["verdict_reason"]
            break
    return (f"  {tag} {rec['source_id']:<16}{rec.get('type',''):<6}"
            f"{rec['elapsed']:>6.1f}s  {detail[:110]}")


# --------------------------------------------------------------------------- #
# 报告
# --------------------------------------------------------------------------- #
def write_markdown(records: list[dict], started: str, stages: list[str]) -> Path:
    REPORTS_DIR.mkdir(parents=True, exist_ok=True)
    path = REPORTS_DIR / f"check-{started}.md"
    ok = [r for r in records if r["verdict"] == "OK"]
    warn = [r for r in records if r["verdict"] == "WARN"]
    bad = [r for r in records if r["verdict"] == "FAIL"]
    lines = [
        f"# 源检测报告 {started}",
        "",
        f"- 阶段：{' + '.join(stages)}",
        f"- 结果：**{len(ok)}/{len(records)} 通过**，{len(warn)} 已知站点侧，{len(bad)} 失败",
        "",
        "| 源 | 类型 | 结论 | 耗时 | 说明 |",
        "|---|---|---|---|---|",
    ]
    for r in records:
        mark = {"OK": "✅", "WARN": "⚠️", "FAIL": "❌"}[r["verdict"]]
        note = _evidence(r) if r["verdict"] == "OK" else (r.get("detail") or _evidence(r))
        note = (note or "").replace("|", "\\|")[:120]
        lines.append(f"| {r['source_id']} | {r.get('type','')} | {mark} "
                     f"{r['verdict']} | {r['elapsed']}s | {note} |")
    if warn:
        lines += ["", "## 已知站点侧（不是本地能修的）", ""]
        for r in warn:
            lines.append(f"- **{r['source_id']}**：{(r.get('detail') or '').strip()[:240]}")
    if bad:
        lines += ["", "## 失败（需要看配置/框架）", ""]
        for r in bad:
            stage = next((s for s in r["stages"].values() if s.get("verdict") == "FAIL"), {})
            lines.append(f"- **{r['source_id']}**（{stage.get('stage')}）："
                         f"`{stage.get('fault')}` {(stage.get('detail') or '')[:240]}")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path
