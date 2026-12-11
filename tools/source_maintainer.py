"""Model-assisted source maintenance via the existing source checker.

`scan` writes the existing list/content/deep source-check report. `propose`
uses an OpenAI-compatible endpoint (CLAW_MODEL_BASE_URL/CLAW_MODEL_NAME) or
DSH headless (`--model-route`). Proposals are always review-only until `apply`.
"""
from __future__ import annotations

import argparse
import base64
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import time
import urllib.request
from pathlib import Path
from typing import Any
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit
from uuid import uuid4

from framework.atomic_io import atomic_write_json, atomic_write_text

ROOT = Path(__file__).resolve().parents[1]
SOURCES = ROOT / "sources"
OUT = ROOT / "reports" / "source_maintenance"
PATCHABLE_KEYS = {
    "list_url", "list_categories_url", "list_categories_next", "works_list_url",
    "list_item", "works_list_item", "detail", "content",
}
PATCHABLE_CONTENT_SELECTORS = {
    "detail.title", "detail.cover", "detail.summary", "detail.tags",
    "content.page.list.root_selector", "content.page.list.fields",
    "content.page.body.root_selector", "content.page.body.fields",
    "content.page.body.root_selector.css", "content.page.body.root_selector.xpath",
    "content.page.body.fields.url.css", "content.page.body.fields.url.xpath",
    "content.chapter.list.root_selector", "content.chapter.list.fields",
    "content.chapter.body.root_selector", "content.chapter.body.fields",
}
NETWORK_FAULTS = {"ANTIBOT", "DNS_ERROR", "TIMEOUT", "TLS_CERT", "CONNECTION_ERROR",
                  "HTTP_403", "HTTP_429", "REQUEST_ERROR", "HTTP_5XX"}
REPAIRABLE_FAULTS = {"SELECTOR_MISS"}
REPAIRABLE_CONTENT_FAULTS = {"DETAIL_EMPTY", "NO_CHAPTER", "IMAGE_EMPTY"}
CONTENT_FAULTS = {"NO_DETAIL", "NO_CHAPTER", "SHORT_TEXT", "IMAGE_EMPTY", "IMAGE_UNREACHABLE",
                  "STREAM_EMPTY", "STREAM_UNREACHABLE", "CONTENT_FAIL"}
SELECTOR_ROOTS = {"list_item", "works_list_item", "list_categories_next", "fields", "root_selector",
                  "list", "body", "episode", "play_url", "play_url_selector", "entry_link_selector"}
SAFE_URL_KEYS = {"url", "body_url", "detail_url", "list_url"}
MAX_PATCHES = 5
MAX_PATCH_BYTES = 64 * 1024

SYSTEM_PROMPT = """你是 Claw 源维护审查器。只分析给定的脱敏 source_check 失败记录和 allowlisted 配置。
只输出 JSON：{"summary":"...","patches":[{"source_id":"...","path":"sources/x.json","json_pointer":["endpoints","discovery"|"detail"|"content",...],"old":"原字符串","new":"新字符串","reason":"证据"}]}
只可提出传入配置中的列表 URL、discovery/detail/content 选择器值修复。禁止代码、凭据、headers、base_url、搜索、cookies、代理、播放 URL 与媒体链路。
超时、403、空列表不能推断新 URL；证据不足时返回空 patches。不得编造站点规则。"""


def _json_load(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8-sig"))


def _source_path(source_id: str) -> Path:
    if not re.fullmatch(r"[a-z0-9][a-z0-9_-]*", source_id):
        raise ValueError("invalid source id")
    path = SOURCES / f"{source_id}.json"
    if path.is_symlink() or path.resolve().parent != SOURCES.resolve() or not path.is_file():
        raise FileNotFoundError(path)
    return path


def _redact(value: Any) -> Any:
    if isinstance(value, dict):
        hidden = {"headers", "cookie", "cookies", "token", "api_key", "authorization", "html", "body"}
        return {str(k): _redact(v) for k, v in value.items() if str(k).lower() not in hidden}
    if isinstance(value, list):
        return [_redact(v) for v in value[:100]]
    if not isinstance(value, str):
        return value
    value = re.sub(r"(?im)(authorization|cookie)\s*:\s*[^\r\n]*", r"\1: [redacted]", value)
    value = re.sub(r"(?i)(authorization|cookie|token|api[_-]?key)\s*[=:]\s*[^\s,;]+",
                   r"\1=[redacted]", value)

    def scrub_url(match):
        parts = urlsplit(match.group(0))
        query = [(k, "[redacted]" if re.search(r"(?i)token|key|sig|auth|cookie", k) else v)
                 for k, v in parse_qsl(parts.query, keep_blank_values=True)]
        return urlunsplit((parts.scheme, parts.netloc.rsplit("@", 1)[-1], parts.path,
                           urlencode(query) if query else "", ""))

    value = re.sub(r"https?://[^\s<>\"']+", scrub_url, value)
    value = re.sub(r"(?i)([?&](?:token|key|sig|auth|cookie)[^=]*=)[^&#\s]+", r"\1[redacted]", value)
    value = re.sub(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}", "[redacted-email]", value)
    return value[:500]


def _safe_record(record: dict) -> dict:
    stages = {}
    for name, stage in (record.get("stages") or {}).items():
        if isinstance(stage, dict):
            stages[name] = {k: _redact(stage[k]) for k in ("stage", "verdict", "fault", "detail", "samples_tried")
                            if stage.get(k) is not None}
    return {"source_id": record.get("source_id"), "type": record.get("type"),
            "name": _redact(record.get("name")), "verdict": record.get("verdict"),
            "fault": record.get("fault"), "stage": record.get("stage"),
            "diagnostic": _redact(record.get("diagnostic", {})),
            "user_report": record.get("user_report", False),
            "user_reason": _redact(record.get("user_reason", "")),
            "user_evidence": _redact(record.get("user_evidence", "")),
            "detail": _redact(record.get("detail")), "stages": stages}


def _source_summary(source_id: str) -> dict:
    path = _source_path(source_id)
    data = _json_load(path)
    discovery = (data.get("endpoints") or {}).get("discovery") or {}
    config = {key: value for key, value in discovery.items() if key in PATCHABLE_KEYS}
    config = _redact(config)
    return {"source_id": source_id, "path": f"sources/{path.name}",
            "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
            "type": data.get("$type"), "name": _redact(data.get("$name")),
            "discovery": _redact(config)}


def _classify_record(record: dict) -> dict:
    if record.get("verdict") != "FAIL" and record.get("user_report") is not True:
        return {"source_id": record.get("source_id"), "state": "healthy", "reason": "source_check passed"}
    stages = record.get("stages") or {}
    failing = next((stage for stage in stages.values()
                    if isinstance(stage, dict) and stage.get("verdict") == "FAIL"), {})
    if not failing:
        failing = {"stage": record.get("stage", "user_report"),
                   "fault": record.get("fault", "USER_REPORTED"),
                   "detail": record.get("detail", "")}
    fault = str(failing.get("fault") or record.get("fault") or "UNKNOWN").upper()
    stage_name = str(failing.get("stage") or "")
    detail = str(failing.get("detail") or record.get("detail") or "")
    diagnostic = record.get("diagnostic") or {}
    if fault == "SELECTOR_MISS" and stage_name == "list" and isinstance(diagnostic, dict):
        list_check = diagnostic.get("list") or {}
        snapshot = list_check.get("snap_info") or {}
        if snapshot.get("error") or snapshot.get("antibot") or not snapshot.get("html_len"):
            fault = str(list_check.get("fault") or "REQUEST_ERROR").upper()
            state = "indeterminate"
        else:
            state = "repair_candidate"
    if fault in NETWORK_FAULTS or any(token in fault for token in ("TIMEOUT", "ANTIBOT", "CONNECTION", "HTTP_5")):
        state = "indeterminate"
    elif fault in REPAIRABLE_FAULTS and stage_name == "list":
        state = "repair_candidate"
    elif fault in CONTENT_FAULTS or stage_name in {"detail", "content", "deep"}:
        state = "content_failure_review"
    else:
        state = "needs_review"
    return {"source_id": record.get("source_id"), "state": state,
            "fault": fault, "stage": stage_name, "detail": _redact(detail)}


def _load_report(report_path: str) -> dict:
    report = _json_load(Path(report_path).resolve())
    records = report.get("records") if isinstance(report, dict) else None
    if not isinstance(records, list):
        raise ValueError("report must contain records[]")
    report_stages = report.get("stages") or []
    stages = report_stages if isinstance(report_stages, list) else []
    failed = [_safe_record(item) for item in records
              if isinstance(item, dict) and (item.get("verdict") == "FAIL" or item.get("user_report") is True)]
    source_ids = sorted({r["source_id"] for r in failed if r.get("source_id")})
    classified = [_classify_record(item) for item in failed]
    return {"started": report.get("started"), "stages": stages,
            "records": failed, "classification": classified,
            "sources": [_source_summary(sid) for sid in source_ids]}


def _model_request(payload: dict, base_url: str, model_name: str, api_key: str | None) -> dict:
    if not base_url.startswith(("http://", "https://")) or not model_name:
        raise ValueError("configure a valid model URL/name or use --model-route")
    body = json.dumps({"model": model_name, "temperature": 0,
                       "response_format": {"type": "json_object"},
                       "messages": [{"role": "system", "content": SYSTEM_PROMPT},
                                    {"role": "user", "content": json.dumps(payload, ensure_ascii=False)}]},
                      ensure_ascii=False).encode()
    headers = {"Content-Type": "application/json"}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"
    req = urllib.request.Request(f"{base_url.rstrip('/')}/chat/completions", body,
                                 headers=headers, method="POST")
    with urllib.request.urlopen(req, timeout=120) as response:
        result = json.loads(response.read().decode("utf-8"))
    content = result["choices"][0]["message"]["content"]
    if isinstance(content, str):
        content = content.strip()
        if content.startswith("```"):
            content = content.split("\n", 1)[1].rsplit("```", 1)[0]
        content = json.loads(content)
    return content


def _validate_patch(patch: dict) -> tuple[Path, list[str], str]:
    if not isinstance(patch, dict):
        raise ValueError("patch must be an object")
    source_id = str(patch.get("source_id") or "")
    path = _source_path(source_id)
    if patch.get("path") != f"sources/{path.name}":
        raise ValueError("patch path must match source id")
    pointer = patch.get("json_pointer")
    if (not isinstance(pointer, list) or len(pointer) < 3 or len(pointer) > 12
            or any(not isinstance(k, str) for k in pointer)
            or pointer[0] != "endpoints" or pointer[1] not in {"discovery", "detail", "content"}):
        raise ValueError("patch is outside allowed endpoints sections")
    section = pointer[1]
    is_discovery = section == "discovery" and pointer[2] in {
        "list_url", "list_categories_url", "list_categories_next", "works_list_url",
        "list_item", "works_list_item"}
    is_content = section in {"detail", "content"}
    is_path = (section == "discovery" and pointer in (
        ["endpoints", "discovery", "list_url"],
        ["endpoints", "discovery", "list_categories_url"]))
    is_content_path = is_content and pointer[-1] in SAFE_URL_KEYS and "play_url" not in pointer
    is_selector = (is_discovery and "play_url" not in pointer
                   and any(key in SELECTOR_ROOTS for key in pointer[2:])
                   and len(pointer) >= 4 and pointer[-1] in {"css", "xpath"})
    is_path = is_path or is_content_path
    content_selector = (section == "content" and pointer[-1] in {"css", "xpath"}
                        and any(key in pointer[2:-1] for key in {"list", "body", "root_selector", "fields"})
                        and "play_url" not in pointer and "media" not in pointer)
    detail_selector = (section == "detail" and len(pointer) == 4
                       and pointer[2] == "fields" and pointer[3] in {"title", "cover", "summary", "tags"})
    if not (is_path or is_selector or content_selector or detail_selector):
        raise ValueError("patch target is outside the maintenance allowlist")
    old, new = patch.get("old"), patch.get("new")
    if not isinstance(old, str) or not isinstance(new, str) or not new or old == new:
        raise ValueError("old/new must be distinct non-empty strings")
    if len(old.encode()) + len(new.encode()) > MAX_PATCH_BYTES:
        raise ValueError("patch too large")
    if is_path:
        parts = urlsplit(new)
        if (not new.startswith("/") or new.startswith("//") or parts.netloc or "\\" in new
                or _redact(new) != new or any(part == ".." for part in parts.path.split("/"))):
            raise ValueError("endpoint URL must be a safe relative path without secret query params")
    elif pointer[-1] == "xpath":
        from lxml.etree import XPath
        XPath(new)
    else:
        from cssselect import GenericTranslator
        GenericTranslator().css_to_xpath(new)
    data = _json_load(path)
    node = data
    for key in pointer:
        if not isinstance(node, dict) or key not in node:
            raise ValueError("JSON pointer not found")
        node = node[key]
    if node != old:
        raise ValueError("patch old value does not match current source")
    return path, pointer, new


def _with_model_result(payload: dict, model: dict) -> dict:
    if not isinstance(model, dict) or not isinstance(model.get("patches"), list):
        raise ValueError("model result must contain patches[]")
    patches = model["patches"]
    if len(patches) > MAX_PATCHES:
        raise ValueError("proposal exceeds patch count limit")
    eligible = {item["source_id"] for item in payload.get("classification", [])
                if item.get("state") in {"repair_candidate", "content_failure_review"}}
    checked = {source["source_id"]: source["sha256"] for source in payload["sources"]}
    normalized = []
    for patch in patches:
        if patch.get("source_id") not in eligible:
            raise ValueError("model patch targets a source without a repairable fault")
        path, _, _ = _validate_patch(patch)
        if checked.get(patch.get("source_id")) != hashlib.sha256(path.read_bytes()).hexdigest():
            raise ValueError("model proposed a source not included in this audit or changed since audit")
        normalized.append({**patch, "sha256": checked[patch["source_id"]]})
    return {"summary": _redact(model.get("summary", "")), "patches": normalized,
            "created_at": time.strftime("%Y%m%d-%H%M%S"), "report_name": payload.get("report_name", "")}


def _write_proposal(proposal: dict) -> Path:
    OUT.mkdir(parents=True, exist_ok=True)
    destination = OUT / f"proposal-{proposal['created_at']}-{uuid4().hex[:8]}.json"
    atomic_write_json(destination, proposal)
    return destination


def propose(report_path: str, base_url: str, model_name: str, api_key: str | None,
            user_feedback: dict | None = None) -> Path:
    payload = _load_report(report_path)
    eligible = any(item["state"] in {"repair_candidate", "content_failure_review"}
                    for item in payload["classification"])
    payload["user_feedback"] = _redact(user_feedback or {})
    model_result = (_model_request(payload, base_url, model_name, api_key) if eligible
                    else {"summary": "No actionable source failure", "patches": []})
    payload["report_name"] = Path(report_path).name
    return _write_proposal(_with_model_result(payload, model_result))


def propose_with_dsh(report_path: str, model_route: str,
                     user_feedback: dict | None = None) -> Path:
    payload = _load_report(report_path)
    eligible = any(item["state"] in {"repair_candidate", "content_failure_review"}
                    for item in payload["classification"])
    payload["user_feedback"] = _redact(user_feedback or {})
    if not eligible:
        return _write_proposal(_with_model_result(payload, {"summary": "No actionable source failure", "patches": []}))
    task = (SYSTEM_PROMPT + "\n\n仅基于下列 JSON 提出补丁：\n" +
            json.dumps(payload, ensure_ascii=False) + "\n只返回指定 JSON，不要解释。")
    launcher = shutil.which("dsh")
    if not launcher:
        raise RuntimeError("dsh headless launcher not found")
    proc = subprocess.run([os.getenv("COMSPEC", "cmd.exe"), "/c", launcher,
                           "--profile", "headless", "-"], cwd=ROOT,
                          input=task, capture_output=True, text=True, encoding="utf-8",
                          timeout=180, check=False)
    if proc.returncode:
        raise RuntimeError(f"当前模型调用失败：{_redact(proc.stderr)[-500:]}")
    result = json.loads(proc.stdout)
    payload["report_name"] = Path(report_path).name
    return _write_proposal(_with_model_result(payload, result))


def apply(proposal_path: str) -> Path:
    proposal = _json_load(Path(proposal_path).resolve())
    patches = proposal.get("patches")
    if not isinstance(patches, list) or not patches or len(patches) > MAX_PATCHES:
        raise ValueError("proposal patch count is invalid")
    grouped: dict[Path, list[dict]] = {}
    seen = set()
    for patch in patches:
        path, pointer, _ = _validate_patch(patch)
        target = (path, tuple(pointer))
        if target in seen:
            raise ValueError("duplicate patch target")
        seen.add(target)
        if patch.get("sha256") != hashlib.sha256(path.read_bytes()).hexdigest():
            raise ValueError("source changed after proposal was created")
        grouped.setdefault(path, []).append(patch)
    candidates, originals = {}, {}
    for path, items in grouped.items():
        original_bytes = path.read_bytes()
        text = original_bytes.decode("utf-8")
        data = json.loads(text.removeprefix("\ufeff"))
        originals[path] = original_bytes
        for patch in items:
            _, pointer, value = _validate_patch(patch)
            node = data
            for key in pointer[:-1]:
                node = node[key]
            node[pointer[-1]] = value
        candidate = json.dumps(data, ensure_ascii=False, indent=2) + "\n"
        from framework.config import SourceConfig
        SourceConfig.from_dict(json.loads(candidate), str(path))
        candidates[path] = candidate
        if path.read_bytes() != original_bytes:
            raise ValueError(f"source changed during validation: {path.name}")
    backup = OUT / f"backup-{time.strftime('%Y%m%d-%H%M%S')}-{uuid4().hex[:8]}.json"
    atomic_write_json(backup, {"files": [{"path": f"sources/{path.name}",
                                          "original_b64": base64.b64encode(original).decode("ascii"),
                                          "applied_sha256": hashlib.sha256(candidates[path].encode()).hexdigest()}
                                         for path, original in originals.items()]})
    applied = []
    try:
        for path, candidate in candidates.items():
            if path.read_bytes() != originals[path]:
                raise ValueError(f"source changed before apply: {path.name}")
            applied.append(path)
            atomic_write_text(path, candidate)
            if path.read_bytes() != candidate.encode():
                raise OSError(f"post-write verification failed: {path.name}")
    except Exception:
        restore_error = None
        for rollback_path in applied:
            try:
                atomic_write_text(rollback_path, originals[rollback_path].decode("utf-8"))
                if rollback_path.read_bytes() != originals[rollback_path]:
                    raise OSError(f"restore verification failed: {rollback_path.name}")
            except Exception as exc:
                restore_error = exc
        if restore_error is None:
            backup.unlink(missing_ok=True)
        else:
            raise RuntimeError(f"apply failed and automatic restore failed; backup retained at {backup}") from restore_error
        raise
    return backup


def verify_after_apply(report_path: str, source_ids: list[str], *, stages: list[str],
                       proxy: str | None = None, timeout: float = 30, retries: int = 1) -> tuple[bool, Path]:
    """Re-run source_check; rollback on failures or a verification exception."""
    backup = Path(report_path)
    from tools.source_check import core
    try:
        records = core.run(ids=source_ids, stages=stages, proxy=proxy, timeout=timeout,
                           retries=retries, threads=1, quiet=True)
        failed = [row for row in records if row.get("verdict") == "FAIL"]
    except Exception:
        rollback(str(backup))
        raise
    if not failed:
        return True, backup
    rollback(str(backup))
    return False, backup


def report_user_issue(source_ids: list[str], reason: str, *, evidence: str = "") -> Path:
    """Persist the reporter's observation separately from measured source health."""
    from tools.source_check import core
    ids = sorted(set(source_ids))
    if not ids:
        raise ValueError("at least one source ID is required")
    registry = core.registry()
    registered = [source_id for source_id in ids if source_id in registry]
    unregistered = sorted(set(ids) - set(registry))
    sources = {source.source_id: source for source in core.load_sources(registered)}
    OUT.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime("%Y%m%d-%H%M%S")
    target = OUT / f"user-report-{stamp}-{uuid4().hex[:8]}.json"
    atomic_write_json(target, {"origin": "user_report", "started": stamp,
        "reason": _redact(reason), "evidence": _redact(evidence), "unregistered": unregistered,
        "sources": [{"source_id": sid, "type": sources[sid].content_type,
                     "name": sources[sid].source_name} for sid in registered if sid in sources]})
    return target


def _automate_candidates(records: list[dict], *, model: str, model_route: str,
                         base_url: str, model_name: str, api_key: str | None,
                         stages: list[str], proxy: str | None,
                         timeout: float, retries: int) -> list[dict]:
    results = []
    for record in records:
        source_id = record.get("source_id")
        if not source_id:
            continue
        first = _fresh_check(source_id, stages=stages, proxy=proxy, timeout=timeout, retries=retries)
        classification, confirmation = _eligible_after_confirmation(
            source_id, first, stages=stages, proxy=proxy, timeout=timeout, retries=retries)
        if classification.get("state") == "transient_or_unconfirmed":
            results.append({"source_id": source_id, "state": classification["state"],
                            "classification": classification})
            continue
        measured = confirmation or first
        check_stages = list(stages)
        if classification.get("state") == "repair_candidate" and "content" not in check_stages:
            check_stages.append("content")
        if classification.get("state") == "repair_candidate":
            selector_state = _classify_record(measured)
            if selector_state.get("state") == "indeterminate":
                results.append({"source_id": source_id, "state": "indeterminate",
                                "classification": selector_state})
                continue
            if selector_state.get("state") == "healthy":
                results.append({"source_id": source_id, "state": "healthy_on_confirmation",
                                "classification": selector_state})
                continue
        report = _save_check_report([measured], check_stages, "confirmed")
        if measured.get("verdict") != "FAIL":
            results.append({"source_id": source_id, "state": "healthy",
                            "classification": classification, "report": str(report)})
            continue
        if classification.get("state") == "indeterminate":
            results.append({"source_id": source_id, "state": "indeterminate",
                            "classification": classification, "report": str(report)})
            continue
        try:
            result = _apply_and_verify(str(report), check_stages, model=model, model_route=model_route,
                                       base_url=base_url, model_name=model_name, api_key=api_key,
                                       proxy=proxy, timeout=timeout, retries=retries)
            results.append({"source_id": source_id, **result, "classification": classification,
                            "report": str(report)})
        except Exception as exc:
            results.append({"source_id": source_id, "state": "repair_error",
                            "error": _redact(f"{type(exc).__name__}: {exc}"), "report": str(report)})
    return results


def maintain_sources(source_ids: list[str], *, model: str, model_route: str = "deepseek-official",
                     base_url: str = "", model_name: str = "", api_key: str | None = None,
                     stages: list[str] | None = None, proxy: str | None = None,
                     timeout: float = 30, retries: int = 1, reason: str = "",
                     evidence: str = "") -> dict:
    """User-triggered check followed by confirmed, bounded repair and verification."""
    user_report = report_user_issue(source_ids, reason, evidence=evidence)
    from tools.source_check import core
    registry = core.registry()
    registered = sorted(set(source_ids) & set(registry))
    results = [{"source_id": source_id, "state": "needs_checker_registration"}
               for source_id in sorted(set(source_ids) - set(registry))]
    selected_stages = stages or ["list", "content"]
    reports = []
    for source_id in registered:
        first = _fresh_check(source_id, stages=selected_stages, proxy=proxy,
                             timeout=timeout, retries=retries)
        classification = _classify_record(first)
        confirmed = first
        if classification["state"] == "repair_candidate":
            classification, confirmed = _eligible_after_confirmation(
                source_id, first, stages=selected_stages, proxy=proxy,
                timeout=timeout, retries=retries)
        if classification["state"] == "transient_or_unconfirmed":
            results.append({"source_id": source_id, "state": "transient_or_unconfirmed",
                            "classification": classification})
            continue
        checked = confirmed or first
        if checked.get("verdict") != "FAIL":
            results.append({"source_id": source_id, "state": "healthy",
                            "classification": classification})
            continue
        measured = _save_check_report([checked], selected_stages, "measured")
        reports.append(str(measured))
        if classification["state"] in {"indeterminate", "transient_or_unconfirmed"}:
            results.append({"source_id": source_id, "state": classification["state"],
                            "classification": classification, "report": str(measured)})
            continue
        confirmed_report = measured
        result = _apply_and_verify(str(confirmed_report), selected_stages, model=model,
                                   model_route=model_route, base_url=base_url,
                                   model_name=model_name, api_key=api_key, proxy=proxy,
                                   timeout=timeout, retries=retries,
                                   user_reason=reason, user_evidence=evidence)
        results.append({"source_id": source_id, **result,
                        "classification": classification, "report": str(confirmed_report)})
    return {"user_report": str(user_report), "check_reports": reports, "results": results}


def _fresh_check(source_id: str, *, stages: list[str], proxy: str | None,
                 timeout: float, retries: int) -> dict:
    from tools.source_check import core
    records = core.run(ids=[source_id], stages=stages, proxy=proxy, timeout=timeout,
                       retries=retries, threads=1, quiet=True)
    if not records:
        return {"source_id": source_id, "verdict": "FAIL", "fault": "NO_CHECK_RESULT",
                "stages": {}}
    return records[0]


def _save_check_report(records: list[dict], stages: list[str], origin: str) -> Path:
    OUT.mkdir(parents=True, exist_ok=True)
    source_ids = sorted({record["source_id"] for record in records if record.get("source_id")})
    path = OUT / f"{origin}-{time.strftime('%Y%m%d-%H%M%S')}-{uuid4().hex[:8]}.json"
    atomic_write_json(path, {"started": time.strftime("%Y%m%d-%H%M%S"), "stages": stages,
        "records": records, "classification": [_classify_record(record) for record in records],
        "sources": [_source_summary(source_id) for source_id in source_ids]})
    return path


def _eligible_after_confirmation(source_id: str, first: dict, *, stages: list[str], proxy: str | None,
                                 timeout: float, retries: int) -> tuple[dict, dict | None]:
    classification = _classify_record(first)
    if classification["state"] != "repair_candidate":
        return classification, first
    second = _fresh_check(source_id, stages=["list"], proxy=proxy, timeout=timeout, retries=retries)
    second_classification = _classify_record(second)
    if second_classification["state"] == "indeterminate":
        return {**second_classification, "confirmation": second_classification}, second
    if second_classification["state"] != "repair_candidate":
        return {**second_classification, "confirmation": second_classification}, second
    return {**classification, "confirmed": True}, second


def _model_proposal(report_path: str, model: str, model_route: str, base_url: str,
                    model_name: str, api_key: str | None, user_feedback: dict | None = None) -> Path:
    return (propose_with_dsh(report_path, model_route, user_feedback) if model == "dsh"
            else propose(report_path, base_url, model_name, api_key, user_feedback))


def _apply_and_verify(report_path: str, stages: list[str], *, model: str, model_route: str,
                       base_url: str, model_name: str, api_key: str | None,
                       proxy: str | None, timeout: float, retries: int,
                       user_reason: str = "", user_evidence: str = "") -> dict:
    proposal = _model_proposal(report_path, model, model_route, base_url, model_name, api_key,
                               {"reason": user_reason, "evidence": user_evidence})
    proposal_data = _json_load(proposal)
    if not proposal_data.get("patches"):
        return {"state": "no_safe_patch", "proposal": str(proposal)}
    source_ids = sorted({patch["source_id"] for patch in proposal_data["patches"]})
    backup = apply(str(proposal))
    try:
        ok, _ = verify_after_apply(str(backup), source_ids, stages=stages, proxy=proxy,
                                   timeout=timeout, retries=retries)
    except Exception:
        rollback(str(backup))
        raise
    return {"state": "verified" if ok else "rolled_back_after_failed_verification",
            "proposal": str(proposal), "backup": str(backup), "verified_sources": source_ids}


def rollback(backup_path: str) -> None:
    backup = _json_load(Path(backup_path).resolve())
    files = backup.get("files")
    if not isinstance(files, list) or not files:
        raise ValueError("backup files missing")
    targets = []
    for entry in files:
        relative = Path(entry.get("path", ""))
        if len(relative.parts) != 2 or relative.parts[0] != "sources" or relative.suffix != ".json":
            raise ValueError("unsafe backup path")
        path = _source_path(relative.stem)
        targets.append((path, entry))
    for path, entry in targets:
        if hashlib.sha256(path.read_bytes()).hexdigest() != entry.get("applied_sha256"):
            raise ValueError(f"source changed after apply; refusing rollback: {path.name}")
        original = base64.b64decode(entry["original_b64"], validate=True)
        json.loads(original.decode("utf-8-sig"))
    for path, entry in targets:
        atomic_write_text(path, base64.b64decode(entry["original_b64"], validate=True).decode("utf-8"))


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)

    def add_maintenance_options(command_parser, *, user_report=False):
        command_parser.add_argument("--stage", required=user_report, default=None if user_report else "list+content")
        command_parser.add_argument("--proxy", default="")
        command_parser.add_argument("--timeout", type=float, default=30)
        command_parser.add_argument("--retries", type=int, default=1)
        command_parser.add_argument("--model-route", default="deepseek-official")
        command_parser.add_argument("--base-url", default=os.getenv("CLAW_MODEL_BASE_URL", ""))
        command_parser.add_argument("--model", default=os.getenv("CLAW_MODEL_NAME", ""))
        if user_report:
            command_parser.add_argument("--reason", required=True)
            command_parser.add_argument("--evidence", default="")

    maintain = sub.add_parser("maintain", help="scan selected or registered sources and safely repair eligible failures")
    maintain.add_argument("--ids", default="", help="comma-separated source IDs")
    maintain.add_argument("--all", action="store_true", help="scan all registered sources")
    maintain.add_argument("--reason", default="scheduled source health check")
    maintain.add_argument("--evidence", default="")
    add_maintenance_options(maintain)

    report = sub.add_parser("report", help="report broken source IDs, then check and maintain them")
    report.add_argument("--ids", required=True)
    add_maintenance_options(report, user_report=True)

    scan = sub.add_parser("scan", help="run source_check without maintenance")
    scan.add_argument("--ids", default="")
    scan.add_argument("--all", action="store_true")
    scan.add_argument("--type", default="")
    scan.add_argument("--stage", default="list+content")
    scan.add_argument("--proxy", default="")
    scan.add_argument("--timeout", type=float, default=30)
    scan.add_argument("--retries", type=int, default=1)
    scan.add_argument("--threads", type=int, default=1)

    prop = sub.add_parser("propose", help="generate a review-only proposal")
    prop.add_argument("--report", required=True)
    prop.add_argument("--base-url", default=os.getenv("CLAW_MODEL_BASE_URL", ""))
    prop.add_argument("--model", default=os.getenv("CLAW_MODEL_NAME", ""))
    prop.add_argument("--model-route", default="")

    app = sub.add_parser("apply", help="apply a reviewed proposal with backup")
    app.add_argument("proposal")
    rb = sub.add_parser("rollback", help="restore a checked backup")
    rb.add_argument("backup")
    args = parser.parse_args(argv)

    if args.command in {"maintain", "report"}:
        stages = [item for item in args.stage.replace(",", "+").split("+") if item]
        if not stages or any(item not in {"list", "content", "deep"} for item in stages):
            parser.error("--stage only accepts list, content and deep")
        ids = [item.strip() for item in args.ids.split(",") if item.strip()]
        from tools.source_check import core
        if args.command == "maintain":
            if not ids and not args.all:
                parser.error("maintain requires --ids or --all")
            selected = ids or sorted(core.registry())
            reason, evidence = args.reason, args.evidence
        else:
            selected, reason, evidence = ids, args.reason, args.evidence
        result = maintain_sources(source_ids=selected, model="openai" if args.base_url else "dsh",
            model_route=args.model_route, base_url=args.base_url, model_name=args.model,
            api_key=os.getenv("CLAW_MODEL_API_KEY"), stages=stages,
            proxy=args.proxy or None, timeout=args.timeout, retries=args.retries,
            reason=reason, evidence=evidence)
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0 if all(row.get("state") in {"healthy", "verified"}
                        for row in result["results"]) else 1

    if args.command == "scan":
        from tools.source_check import core
        stages = [item for item in args.stage.replace(",", "+").split("+") if item]
        if not stages or any(item not in core.STAGES for item in stages):
            parser.error("invalid --stage; use list,content,deep")
        ids = [item for item in args.ids.split(",") if item] or None
        types = [item for item in args.type.split(",") if item] or None
        if not ids and not args.all and not types:
            parser.error("scan requires --ids, --all or --type")
        records = core.run(ids=ids, types=types, stages=stages, proxy=args.proxy or None,
                           timeout=args.timeout, retries=args.retries, threads=max(1, args.threads))
        return 0 if records and all(record.get("verdict") != "FAIL" for record in records) else 1
    if args.command == "propose":
        output = (propose_with_dsh(args.report, args.model_route) if args.model_route
                  else propose(args.report, args.base_url, args.model, os.getenv("CLAW_MODEL_API_KEY")))
        print(output)
        return 0
    if args.command == "apply":
        print(apply(args.proposal))
        return 0
    rollback(args.backup)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
