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
    source = sources / "demo.json"
    source.write_text(json.dumps({
        "$id": "demo", "$name": "Demo", "$type": "novel",
        "transports": {"base_url": "https://example.test"},
        "endpoints": {"discovery": {"list_url": "/old",
            "list_paginator": {"type": "increment"},
            "works_list_item": {"root_selector": {"css": ".old-card"}, "fields": {}}}},
    }), encoding="utf-8")
    return source, out


def _proposal(source, old="/old", new="/new"):
    return {"patches": [{"source_id": "demo", "path": "sources/demo.json",
        "sha256": maintainer.hashlib.sha256(source.read_bytes()).hexdigest(),
        "json_pointer": ["endpoints", "discovery", "list_url"],
        "old": old, "new": new, "reason": "verified evidence"}]}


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
    original = source.read_bytes()
    with pytest.raises(ValueError):
        maintainer.apply(str(proposal))
    assert source.read_bytes() == original
    assert not list(out.glob("backup-*.json"))


def test_model_input_is_redacted_and_source_summary_is_allowlisted(tmp_path, monkeypatch):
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
    report = maintainer._safe_record({"source_id": "demo", "detail":
        "GET https://example.test/list?token=topsecret failed; Authorization: Bearer secret",
        "stages": {"list": {"detail": "Cookie: private-session"}}})
    assert all(secret not in json.dumps(report) for secret in
               ("topsecret", "Bearer secret", "private-session"))


def test_content_patch_allows_body_selector_but_never_player_or_media_url(tmp_path, monkeypatch):
    source, _ = _fixture(tmp_path, monkeypatch)
    data = json.loads(source.read_text(encoding="utf-8"))
    data["endpoints"]["content"] = {"page": {"body": {"root_selector": {"css": "img.page"}}},
                                  "episode": {"play_url": {"url": "/play"}}}
    source.write_text(json.dumps(data), encoding="utf-8")
    patch = {"source_id": "demo", "path": "sources/demo.json",
             "json_pointer": ["endpoints", "content", "page", "body", "root_selector", "css"],
             "old": "img.page", "new": "img.page-image"}
    assert maintainer._validate_patch(patch)[2] == "img.page-image"
    denied = {**patch, "json_pointer": ["endpoints", "content", "episode", "play_url", "url"],
              "old": "/play", "new": "/new-play"}
    with pytest.raises(ValueError):
        maintainer._validate_patch(denied)


def test_patch_scope_selectors_stale_hash_and_duplicate_targets_are_rejected(tmp_path, monkeypatch):
    source, out = _fixture(tmp_path, monkeypatch)
    patch = _proposal(source)["patches"][0]
    for pointer in (["transports", "base_url"], ["endpoints", "discovery", "detail"],
                    ["endpoints", "discovery", "list_paginator", "type"]):
        with pytest.raises(ValueError):
            maintainer._validate_patch({**patch, "json_pointer": pointer})
    selector = ["endpoints", "discovery", "works_list_item", "root_selector", "css"]
    config = json.loads(source.read_text(encoding="utf-8"))
    old = config["endpoints"]["discovery"]["works_list_item"]["root_selector"]["css"]
    with pytest.raises(Exception):
        maintainer._validate_patch({**patch, "json_pointer": selector, "old": old, "new": "["})
    with pytest.raises(ValueError, match="old value"):
        maintainer._validate_patch({**patch, "old": "/stale"})
    proposal = out / "proposal.json"
    proposal.parent.mkdir()
    proposal.write_text(json.dumps({"patches": [patch, patch]}), encoding="utf-8")
    with pytest.raises(ValueError, match="duplicate patch target"):
        maintainer.apply(str(proposal))


def test_failure_classifier_distinguishes_network_structure_and_content():
    records = [
        {"source_id": "demo", "verdict": "OK"},
        {"source_id": "demo", "verdict": "FAIL", "stages": {"list": {
            "stage": "list", "fault": "SELECTOR_MISS", "verdict": "FAIL"}}},
        {"source_id": "demo", "verdict": "FAIL", "stages": {"list": {
            "stage": "list", "fault": "TIMEOUT", "verdict": "FAIL"}}},
        {"source_id": "demo", "verdict": "FAIL", "stages": {"content": {
            "stage": "content", "fault": "STREAM_UNREACHABLE", "verdict": "FAIL"}}},
    ]
    assert [maintainer._classify_record(r)["state"] for r in records] == [
        "healthy", "repair_candidate", "indeterminate", "content_failure_review"]


def test_cli_parser_accepts_automated_and_user_report_modes(tmp_path, monkeypatch):
    from types import SimpleNamespace
    _, out = _fixture(tmp_path, monkeypatch)
    monkeypatch.setattr(maintainer, "OUT", out)
    monkeypatch.setattr("tools.source_check.core.registry", lambda: {"demo": {}})
    monkeypatch.setattr("tools.source_check.core.load_sources", lambda ids: [
        SimpleNamespace(source_id="demo", content_type="novel", source_name="Demo")])
    report = maintainer.report_user_issue(["demo"], "broken", evidence="chapter fails")
    data = json.loads(report.read_text(encoding="utf-8"))
    assert data["sources"][0] == {"source_id": "demo", "type": "novel", "name": "Demo"}
    assert data["reason"] == "broken" and data["evidence"] == "chapter fails"
    assert "records" not in data


def test_classifier_handles_recovery_and_user_report_without_forging_checker_failure():
    healthy = {"source_id": "demo", "verdict": "OK"}
    user = {"source_id": "demo", "verdict": "USER_REPORTED", "user_report": True,
            "user_reason": "broken", "stages": {}}
    assert maintainer._classify_record(healthy)["state"] == "healthy"
    assert maintainer._classify_record(user)["state"] == "needs_review"


def test_user_report_handles_unregistered_source_without_checking_it(tmp_path, monkeypatch):
    _, out = _fixture(tmp_path, monkeypatch)
    monkeypatch.setattr(maintainer, "OUT", out)
    monkeypatch.setattr("tools.source_check.core.registry", lambda: {})
    monkeypatch.setattr("tools.source_check.core.load_sources", lambda _ids: [])
    report = maintainer.report_user_issue(["unknown"], "source missing")
    result = maintainer.maintain_sources(["unknown"], model="dsh", model_route="route",
        stages=["list"], reason="source missing")
    assert result["results"][0]["state"] == "needs_checker_registration"
    assert json.loads(report.read_text(encoding="utf-8"))["sources"] == []


def test_empty_source_selection_is_rejected_before_maintenance(tmp_path, monkeypatch):
    _, out = _fixture(tmp_path, monkeypatch)
    monkeypatch.setattr(maintainer, "OUT", out)
    monkeypatch.setattr("tools.source_check.core.registry", lambda: {})
    monkeypatch.setattr("tools.source_check.core.load_sources", lambda _ids: [])
    with pytest.raises(ValueError, match="at least one source ID"):
        maintainer.maintain_sources([], model="dsh")


def test_classifier_treats_selector_miss_with_network_snapshot_as_indeterminate():
    record = {"source_id": "demo", "verdict": "FAIL", "stages": {"list": {
        "stage": "list", "fault": "SELECTOR_MISS", "verdict": "FAIL"}},
        "diagnostic": {"list": {"fault": "REQUEST_ERROR", "snap_info": {
            "error": "ReadTimeout", "html_len": 0}}}}
    assert maintainer._classify_record(record)["state"] == "indeterminate"


def test_user_entry_checks_before_any_repair(tmp_path, monkeypatch):
    from types import SimpleNamespace
    source, out = _fixture(tmp_path, monkeypatch)
    monkeypatch.setattr(maintainer, "OUT", out)
    out.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr("tools.source_check.core.registry", lambda: {"demo": {}})
    monkeypatch.setattr("tools.source_check.core.load_sources", lambda ids: [
        SimpleNamespace(source_id="demo", content_type="novel", source_name="Demo")])
    checks = iter([
        {"source_id": "demo", "verdict": "FAIL", "stages": {"list": {
            "stage": "list", "fault": "SELECTOR_MISS", "verdict": "FAIL"}}},
        {"source_id": "demo", "verdict": "FAIL", "stages": {"list": {
            "stage": "list", "fault": "SELECTOR_MISS", "verdict": "FAIL"}}},
    ])
    monkeypatch.setattr(maintainer, "_fresh_check", lambda *_args, **_kwargs: next(checks))
    monkeypatch.setattr(maintainer, "_apply_and_verify", lambda *_args, **_kwargs: {"state": "no_safe_patch"})
    result = maintainer.maintain_sources(["demo"], model="dsh", model_route="route",
        stages=["list"], reason="user observed broken")
    report = json.loads(Path(result["user_report"]).read_text(encoding="utf-8"))
    assert report["sources"][0]["source_id"] == "demo"
    assert result["results"][0]["state"] == "no_safe_patch"
    assert json.loads(source.read_text(encoding="utf-8"))["endpoints"]["discovery"]["list_url"] == "/old"


def test_user_healthy_after_fresh_check_is_not_sent_to_model(tmp_path, monkeypatch):
    from types import SimpleNamespace
    _, out = _fixture(tmp_path, monkeypatch)
    monkeypatch.setattr(maintainer, "OUT", out)
    monkeypatch.setattr("tools.source_check.core.registry", lambda: {"demo": {}})
    monkeypatch.setattr("tools.source_check.core.load_sources", lambda ids: [
        SimpleNamespace(source_id="demo", content_type="novel", source_name="Demo")])
    monkeypatch.setattr(maintainer, "_fresh_check", lambda *_args, **_kwargs: {
        "source_id": "demo", "verdict": "OK", "stages": {"list": {"stage": "list", "verdict": "OK"}}})
    monkeypatch.setattr(maintainer, "_apply_and_verify", lambda *_args, **_kwargs: pytest.fail("healthy source must not be repaired"))
    result = maintainer.maintain_sources(["demo"], model="dsh", model_route="route", stages=["list"])
    assert result["results"][0]["state"] == "healthy"


def test_model_auto_flow_applies_then_verifies_or_rolls_back(tmp_path, monkeypatch):
    source, out = _fixture(tmp_path, monkeypatch)
    report = out / "report.json"
    report.parent.mkdir()
    report.write_text(json.dumps({"stages": ["list"], "records": [{
        "source_id": "demo", "verdict": "FAIL", "detail": "selector",
        "stages": {"list": {"stage": "list", "fault": "SELECTOR_MISS", "verdict": "FAIL"}},
    }]}), encoding="utf-8")
    checks = iter([
        {"source_id": "demo", "verdict": "FAIL", "fault": "SELECTOR_MISS", "stage": "list",
         "stages": {"list": {"stage": "list", "fault": "SELECTOR_MISS", "verdict": "FAIL"}}},
        {"source_id": "demo", "verdict": "FAIL", "fault": "SELECTOR_MISS", "stage": "list",
         "stages": {"list": {"stage": "list", "fault": "SELECTOR_MISS", "verdict": "FAIL"}}},
        {"source_id": "demo", "verdict": "FAIL", "fault": "SELECTOR_MISS", "stage": "list",
         "stages": {"list": {"stage": "list", "fault": "SELECTOR_MISS", "verdict": "FAIL"}}},
        {"source_id": "demo", "verdict": "OK", "stages": {"list": {"stage": "list", "verdict": "OK"}}},
    ])
    monkeypatch.setattr(maintainer, "_fresh_check", lambda *_args, **_kw: next(checks))
    def propose_model(path, _model):
        payload = maintainer._load_report(path)
        model = {"summary": "selector repair", "patches": [{
            "source_id": "demo", "path": "sources/demo.json", "json_pointer": [
                "endpoints", "discovery", "list_url"], "old": "/old", "new": "/new",
                "reason": "evidence"}]}
        return maintainer._write_proposal(maintainer._with_model_result(payload, model))
    monkeypatch.setattr(maintainer, "propose_with_dsh", propose_model)
    from types import SimpleNamespace
    monkeypatch.setattr("tools.source_check.core.registry", lambda: {"demo": {}})
    monkeypatch.setattr("tools.source_check.core.load_sources", lambda ids: [
        SimpleNamespace(source_id="demo", content_type="novel", source_name="Demo")])
    def save_report(records, stages, origin):
        report.write_text(json.dumps({"stages": stages, "records": records,
            "classification": [maintainer._classify_record(record) for record in records],
            "sources": [maintainer._source_summary("demo")]}), encoding="utf-8")
        return report
    monkeypatch.setattr(maintainer, "_save_check_report", save_report)
    def apply_patch(path, _route):
        payload = maintainer._load_report(path)
        patch = _proposal(source)["patches"][0]
        proposal = maintainer._write_proposal(maintainer._with_model_result(
            payload, {"summary": "selector repair", "patches": [patch]}))
        return proposal
    monkeypatch.setattr(maintainer, "propose_with_dsh", apply_patch)
    monkeypatch.setattr(maintainer, "verify_after_apply", lambda backup, ids, **kwargs: (True, Path(backup)))
    result = maintainer.maintain_sources(["demo"], model="dsh", model_route="route",
        stages=["list"], timeout=1, retries=0)
    assert result["results"][0]["state"] == "verified"
    assert json.loads(source.read_text(encoding="utf-8"))["endpoints"]["discovery"]["list_url"] == "/new"
    backups = list(out.glob("backup-*.json"))
    assert len(backups) == 1
    backup_data = json.loads(backups[0].read_text(encoding="utf-8"))
    assert backup_data["files"][0]["applied_sha256"] == maintainer.hashlib.sha256(source.read_bytes()).hexdigest()


def test_apply_partial_write_failure_restores_original_files(tmp_path, monkeypatch):
    source, out = _fixture(tmp_path, monkeypatch)
    original = source.read_bytes()
    second = out.parent / "sources" / "other.json"
    second.write_text(json.dumps({"$id": "demo", "$name": "Demo", "$type": "novel",
        "transports": {"base_url": "https://example.test"},
        "endpoints": {"discovery": {"list_url": "/old"}}}), encoding="utf-8")
    def two_source_proposal():
        first = _proposal(source)["patches"][0]
        second_patch = {**first, "source_id": "other", "path": "sources/other.json",
                        "sha256": maintainer.hashlib.sha256(second.read_bytes()).hexdigest()}
        return {"patches": [first, second_patch]}
    proposal = out / "proposal.json"
    proposal.parent.mkdir()
    proposal.write_text(json.dumps(two_source_proposal()), encoding="utf-8")
    original_write = maintainer.atomic_write_text
    calls = 0
    def fail_second_write(path, text, *args, **kwargs):
        nonlocal calls
        if "other.json" in str(path) and calls == 1:
            calls += 1
            raise OSError("disk full")
        calls += 1
        return original_write(path, text, *args, **kwargs)
    monkeypatch.setattr(maintainer, "atomic_write_text", fail_second_write)
    with pytest.raises(OSError, match="disk full"):
        maintainer.apply(str(proposal))
    assert source.read_bytes() == original
    assert json.loads(second.read_text(encoding="utf-8"))["endpoints"]["discovery"]["list_url"] == "/old"
    assert not list(out.glob("backup-*.json"))


def test_content_failure_after_patch_rolls_back_source(tmp_path, monkeypatch):
    from types import SimpleNamespace
    source, out = _fixture(tmp_path, monkeypatch)
    out.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(maintainer, "OUT", out)
    monkeypatch.setattr("tools.source_check.core.registry", lambda: {"demo": {}})
    monkeypatch.setattr("tools.source_check.core.load_sources", lambda ids: [
        SimpleNamespace(source_id="demo", content_type="novel", source_name="Demo")])
    checks = iter([
        {"source_id": "demo", "verdict": "FAIL", "fault": "SELECTOR_MISS", "stage": "list",
         "stages": {"list": {"stage": "list", "fault": "SELECTOR_MISS", "verdict": "FAIL"}}},
        {"source_id": "demo", "verdict": "FAIL", "fault": "SELECTOR_MISS", "stage": "list",
         "stages": {"list": {"stage": "list", "fault": "SELECTOR_MISS", "verdict": "FAIL"}}},
        {"source_id": "demo", "verdict": "FAIL", "fault": "NO_CHAPTER", "stage": "content",
         "stages": {"content": {"stage": "content", "fault": "NO_CHAPTER", "verdict": "FAIL"}}},
    ])
    monkeypatch.setattr(maintainer, "_fresh_check", lambda *_args, **_kwargs: next(checks))
    def save_report(records, stages, origin):
        report = out / f"{origin}.json"
        report.write_text(json.dumps({"stages": stages, "records": records,
            "classification": [maintainer._classify_record(item) for item in records],
            "sources": [maintainer._source_summary("demo")]}), encoding="utf-8")
        return report
    monkeypatch.setattr(maintainer, "_save_check_report", save_report)
    def model_patch(path, _route):
        payload = maintainer._load_report(path)
        patch = _proposal(source)["patches"][0]
        proposal = maintainer._write_proposal(maintainer._with_model_result(
            payload, {"summary": "list selector", "patches": [patch]}))
        return proposal
    monkeypatch.setattr(maintainer, "propose_with_dsh", model_patch)
    result = maintainer.maintain_sources(["demo"], model="dsh", model_route="route", stages=["list", "content"])
    assert result["results"][0]["state"] == "rolled_back_after_failed_verification"
    assert json.loads(source.read_text(encoding="utf-8"))["endpoints"]["discovery"]["list_url"] == "/old"


def test_apply_and_verify_rolls_back_if_verification_raises(tmp_path, monkeypatch):
    source, out = _fixture(tmp_path, monkeypatch)
    proposal = out / "proposal.json"
    proposal.parent.mkdir()
    proposal.write_text(json.dumps(_proposal(source)), encoding="utf-8")
    monkeypatch.setattr(maintainer, "verify_after_apply", lambda *_args, **_kwargs: (_ for _ in ()).throw(RuntimeError("offline")))
    monkeypatch.setattr(maintainer, "_model_proposal", lambda *_args: proposal)
    with pytest.raises(RuntimeError, match="offline"):
        maintainer._apply_and_verify("check", ["list"], model="dsh", model_route="route",
            base_url="", model_name="", api_key=None, proxy=None, timeout=1, retries=0)
    assert json.loads(source.read_text(encoding="utf-8"))["endpoints"]["discovery"]["list_url"] == "/old"
    backups = list(out.glob("backup-*.json"))
    assert len(backups) == 1
    original = maintainer.base64.b64decode(json.loads(backups[0].read_text(encoding="utf-8"))["files"][0]["original_b64"])
    assert source.read_bytes() == original
