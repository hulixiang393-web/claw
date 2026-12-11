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
    "list_item", "works_list_item",
}
SELECTOR_ROOTS = {"list_item", "works_list_item", "list_categories_next"}
MAX_PATCHES = 5
MAX_PATCH_BYTES = 64 * 1024

SYSTEM_PROMPT = """你是 Claw 源维护审查器。只分析给定的脱敏 source_check 失败记录和 discovery 配置摘要。
只输出 JSON：{"summary":"...","patches":[{"source_id":"...","path":"sources/x.json","json_pointer":["endpoints","discovery",...],"old":"原字符串","new":"新字符串","reason":"证据"}]}
只能提议发现列表、分类目录、列表选择器的字符串值小补丁。禁止改代码、凭据、headers、base_url、搜索、详情和播放。
超时、403、空列表都不足以推断新 URL；不能从给定证据证明时返回空 patches。不得编造网站规则。"""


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
            stages[name] = {k: _redact(stage[k]) for k in ("verdict", "fault", "detail", "samples_tried")
                            if stage.get(k) is not None}
    return {"source_id": record.get("source_id"), "type": record.get("type"),
            "name": _redact(record.get("name")), "verdict": record.get("verdict"),
            "fault": record.get("fault"), "detail": _redact(record.get("detail")), "stages": stages}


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


def _load_report(report_path: str) -> dict:
    report = _json_load(Path(report_path).resolve())
    records = report.get("records") if isinstance(report, dict) else None
    if not isinstance(records, list):
        raise ValueError("report must contain records[]")
    failed = [_safe_record(item) for item in records
              if isinstance(item, dict) and item.get("verdict") == "FAIL"]
    source_ids = sorted({r["source_id"] for r in failed if r.get("source_id")})
    return {"started": report.get("started"), "stages": report.get("stages"),
            "records": failed, "sources": [_source_summary(sid) for sid in source_ids]}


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
            or pointer[:2] != ["endpoints", "discovery"]):
        raise ValueError("only endpoints.discovery patches are allowed")
    is_path = pointer in (["endpoints", "discovery", "list_url"],
                          ["endpoints", "discovery", "list_categories_url"])
    is_selector = (pointer[2] in SELECTOR_ROOTS and len(pointer) >= 4
                   and pointer[-1] in {"css", "xpath"})
    if not (is_path or is_selector):
        raise ValueError("patch target is outside the discovery allowlist")
    old, new = patch.get("old"), patch.get("new")
    if not isinstance(old, str) or not isinstance(new, str) or not new or old == new:
        raise ValueError("old/new must be distinct non-empty strings")
    if len(old.encode()) + len(new.encode()) > MAX_PATCH_BYTES:
        raise ValueError("patch too large")
    if is_path:
        parts = urlsplit(new)
        if not new.startswith("/") or new.startswith("//") or parts.netloc or "\\" in new \
                or _redact(new) != new:
            raise ValueError("list URL must be a safe relative path without secret query params")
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
    checked = {source["source_id"]: source["sha256"] for source in payload["sources"]}
    normalized = []
    for patch in patches:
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


def propose(report_path: str, base_url: str, model_name: str, api_key: str | None) -> Path:
    payload = _load_report(report_path)
    model_result = (_model_request(payload, base_url, model_name, api_key) if payload["records"]
                    else {"summary": "No failed sources", "patches": []})
    payload["report_name"] = Path(report_path).name
    return _write_proposal(_with_model_result(payload, model_result))


def propose_with_dsh(report_path: str, model_route: str) -> Path:
    payload = _load_report(report_path)
    if not payload["records"]:
        return _write_proposal(_with_model_result(payload, {"summary": "No failed sources", "patches": []}))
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
    for path, candidate in candidates.items():
        if path.read_bytes() != originals[path]:
            raise ValueError(f"source changed before apply: {path.name}")
        atomic_write_text(path, candidate)
    for path, candidate in candidates.items():
        if path.read_bytes() != candidate.encode():
            for rollback_path, original in originals.items():
                atomic_write_text(rollback_path, original.decode("utf-8"))
            backup.unlink(missing_ok=True)
            raise OSError(f"post-write verification failed: {path.name}")
    return backup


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
    scan = sub.add_parser("scan", help="run source_check")
    scan.add_argument("--ids", default="")
    scan.add_argument("--all", action="store_true")
    scan.add_argument("--type", default="")
    scan.add_argument("--stage", default="list+content", help="list,content,deep combinations")
    scan.add_argument("--proxy", default="")
    scan.add_argument("--timeout", type=float, default=30)
    scan.add_argument("--retries", type=int, default=1)
    scan.add_argument("--threads", type=int, default=1)
    prop = sub.add_parser("propose", help="ask configured model for a review-only proposal")
    prop.add_argument("--report", required=True)
    prop.add_argument("--base-url", default=os.getenv("CLAW_MODEL_BASE_URL", ""))
    prop.add_argument("--model", default=os.getenv("CLAW_MODEL_NAME", ""))
    prop.add_argument("--model-route", default="")
    app = sub.add_parser("apply", help="validate and apply proposal with backup")
    app.add_argument("proposal")
    rb = sub.add_parser("rollback", help="restore a checked backup")
    rb.add_argument("backup")
    args = parser.parse_args(argv)
    if args.command == "scan":
        from tools.source_check import core
        valid_stages = {"list", "content", "deep"}
        stages = [item for item in args.stage.replace(",", "+").split("+") if item]
        if not stages or any(stage not in valid_stages for stage in stages):
            parser.error("--stage only accepts list, content and deep")
        ids = [item for item in args.ids.split(",") if item] or None
        types = [item for item in args.type.split(",") if item] or None
        if not ids and not args.all and not types:
            parser.error("scan requires --ids, --all or --type")
        core.run(ids=ids, types=types, stages=stages,
                 proxy=args.proxy or None, timeout=args.timeout, retries=args.retries, threads=max(1, args.threads))
    elif args.command == "propose":
        output = (propose_with_dsh(args.report, args.model_route) if args.model_route
                  else propose(args.report, args.base_url, args.model, os.getenv("CLAW_MODEL_API_KEY")))
        print(output)
    elif args.command == "apply":
        print(apply(args.proposal))
    else:
        rollback(args.backup)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
