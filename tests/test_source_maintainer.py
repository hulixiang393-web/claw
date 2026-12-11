import json
from pathlib import Path

import pytest

from tools import source_maintainer as maintainer


def _fixture(tmp_path, monkeypatch):
    sources = tmp_path / "sources"
    sources.mkdir()
    out = tmp_path / "reports"
    monkeypatch.setattr(maintainer, "SOURCES", sources)
    monkeypatch.setattr(maintainer, "OUT", out)
    path = sources / "demo.json"
    path.write_text(json.dumps({
        "$id": "demo", "$name": "Demo", "$type": "novel",
        "transports": {"base_url": "https://example.test"},
        "endpoints": {"discovery": {
            "list_url": "/old",
            "list_paginator": {"type": "increment"},
            "works_list_item": {"root_selector": {"css": ".old-card"}, "fields": {}},
        }},
    }, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return path, out


def _proposal(source, old="/old", new="/new"):
    return {"patches": [{
        "source_id": "demo", "path": "sources/demo.json",
        "sha256": maintainer.hashlib.sha256(source.read_bytes()).hexdigest(),
        "json_pointer": ["endpoints", "discovery", "list_url"],
        "old": old, "new": new, "reason": "Verified source navigation",
    }]}


def test_apply_and_rollback_preserve_bytes_and_refuse_later_edits(tmp_path, monkeypatch):
    source, out = _fixture(tmp_path, monkeypatch)
    original = source.read_bytes()
    proposal = out / "proposal.json"
    proposal.parent.mkdir()
    proposal.write_text(json.dumps(_proposal(source)), encoding="utf-8")
    backup = maintainer.apply(str(proposal))
    assert json.loads(source.read_text(encoding="utf-8"))["endpoints"]["discovery"]["list_url"] == "/new"
    maintainer.rollback(str(backup))
    assert source.read_bytes() == original
    proposal.write_text(json.dumps(_proposal(source)), encoding="utf-8")
    backup = maintainer.apply(str(proposal))
    source.write_text(source.read_text(encoding="utf-8").replace("/new", "/manual"), encoding="utf-8")
    with pytest.raises(ValueError, match="refusing rollback"):
        maintainer.rollback(str(backup))


def test_invalid_patch_batch_writes_nothing(tmp_path, monkeypatch):
    source, out = _fixture(tmp_path, monkeypatch)
    proposal = out / "proposal.json"
    proposal.parent.mkdir()
    valid = _proposal(source)["patches"][0]
    invalid = {**valid, "json_pointer": ["transports", "base_url"]}
    proposal.write_text(json.dumps({"patches": [valid, invalid]}), encoding="utf-8")
    before = source.read_bytes()
    with pytest.raises(ValueError):
        maintainer.apply(str(proposal))
    assert source.read_bytes() == before
    assert not list(out.glob("backup-*.json"))


def test_failed_report_data_is_redacted_and_source_summary_is_allowlisted(tmp_path, monkeypatch):
    source, _ = _fixture(tmp_path, monkeypatch)
    data = json.loads(source.read_text(encoding="utf-8"))
    data["transports"]["headers"] = {"Cookie": "sid=secret-cookie"}
    data["endpoints"]["discovery"]["list_url"] = "/list?auth_key=secret-query"
    data["endpoints"]["discovery"]["unknown"] = {"api_key": "hidden"}
    source.write_text(json.dumps(data), encoding="utf-8")
    safe = maintainer._source_summary("demo")
    encoded = json.dumps(safe)
    assert all(secret not in encoded for secret in ("secret-cookie", "secret-query", "hidden"))
    assert "[redacted]" in safe["discovery"]["list_url"]
    source.write_text(json.dumps(data | {"endpoints": {"discovery": {"list_url": "/ordinary-list"}}}), encoding="utf-8")
    safe = maintainer._source_summary("demo")
    assert safe["discovery"]["list_url"] == "/ordinary-list"

    report = maintainer._safe_record({
        "source_id": "demo", "detail": "GET https://example.test/list?token=topsecret failed; Authorization: Bearer secret",
        "stages": {"list": {"detail": "Cookie: private-session"}},
    })
    encoded = json.dumps(report)
    assert all(secret not in encoded for secret in ("topsecret", "Bearer secret", "private-session"))


def test_patch_scope_syntax_stale_source_and_duplicate_targets_are_rejected(tmp_path, monkeypatch):
    source, out = _fixture(tmp_path, monkeypatch)
    patch = _proposal(source)["patches"][0]
    for pointer in (["transports", "base_url"], ["endpoints", "discovery", "detail"],
                    ["endpoints", "discovery", "list_paginator", "type"]):
        with pytest.raises(ValueError):
            maintainer._validate_patch({**patch, "json_pointer": pointer})
    selector = ["endpoints", "discovery", "works_list_item", "root_selector", "css"]
    data = json.loads(source.read_text(encoding="utf-8"))
    old = data["endpoints"]["discovery"]["works_list_item"]["root_selector"]["css"]
    selector_patch = {**patch, "json_pointer": selector, "old": old, "new": "["}
    with pytest.raises(Exception):
        maintainer._validate_patch(selector_patch)
    with pytest.raises(ValueError, match="old value"):
        maintainer._validate_patch({**patch, "old": "/stale"})

    proposal = out / "proposal.json"
    proposal.parent.mkdir()
    proposal.write_text(json.dumps({"patches": [patch, patch]}), encoding="utf-8")
    with pytest.raises(ValueError, match="duplicate patch target"):
        maintainer.apply(str(proposal))


def test_proposal_is_review_only_and_limited_to_failed_sources(tmp_path, monkeypatch):
    source, out = _fixture(tmp_path, monkeypatch)
    report = tmp_path / "check.json"
    report.write_text(json.dumps({"records": [
        {"source_id": "demo", "verdict": "FAIL", "detail": "selector missed"},
        {"source_id": "not-a-source", "verdict": "OK"},
    ]}), encoding="utf-8")
    payload = maintainer._load_report(str(report))
    assert [row["source_id"] for row in payload["sources"]] == ["demo"]
    before = source.read_bytes()
    proposal_file = maintainer._write_proposal(
        maintainer._with_model_result(payload, {"patches": [], "summary": "no evidence"}))
    assert proposal_file.is_file()
    assert source.read_bytes() == before
