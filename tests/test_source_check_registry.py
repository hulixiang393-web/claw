"""源检测工具（tools/source_check）的登记表与判定测试。

覆盖（全部离线，不联网）：
- 登记表与 sources/*.json 一一对应（新增源忘登记会被抓出来）
- 每个登记文件的 expect / type 合法
- judge()：OK / WARN（命中 known_issues）/ FAIL 三种判定
- _record_reason()：能从 content、deep 三种结构里挖出原因
- 报告写出 markdown 表格

运行：python -m pytest tests/test_source_check_registry.py -q
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pytest  # noqa: E402

from tools.source_check import core  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent


@pytest.fixture(scope="module")
def reg() -> dict:
    return core.registry()


def _source_ids() -> set[str]:
    ids = set()
    for p in (ROOT / "sources").glob("*.json"):
        data = json.loads(p.read_text(encoding="utf-8"))
        if data.get("$id") and data.get("$type") in core.TYPES:
            ids.add(data["$id"])
    return ids


def test_registry_covers_every_source(reg):
    assert _source_ids() <= set(reg), "有源没建登记文件"
    assert len(reg) >= 50


def test_registry_specs_are_well_formed(reg):
    for sid, spec in reg.items():
        assert spec["type"] in core.TYPES, sid
        expect = spec["expect"]
        for key in ("chapters", "samples"):
            assert isinstance(expect[key], int) and expect[key] >= 1, (sid, key)
        assert isinstance(spec["quirks"], (tuple, list)), sid
        assert isinstance(spec["known_issues"], (tuple, list)), sid


def test_registry_module_names_match_ids(reg):
    for sid, spec in reg.items():
        assert spec["module"].endswith("." + sid.replace("-", "_")), (sid, spec["module"])


def test_known_issue_needles_are_strings(reg):
    for sid, spec in reg.items():
        for issue in spec["known_issues"]:
            needles = issue["contains"]
            needles = [needles] if isinstance(needles, str) else list(needles)
            assert needles and all(isinstance(n, str) and n for n in needles), sid
            assert issue.get("reason"), sid


# --------------------------------------------------------------------------- #
def test_judge_ok():
    assert core.judge({"ok": True}, {}) == ("OK", "")


def test_judge_warn_when_known_issue_matches():
    spec = {"known_issues": ({"contains": ("image/png", "占位"), "reason": "站点侧占位图"},)}
    rec = {"ok": False, "content_type": "image/png"}
    assert core.judge(rec, spec) == ("WARN", "站点侧占位图")


def test_judge_fail_without_known_issue():
    spec = {"known_issues": ({"contains": "522", "reason": "站点侧"},)}
    rec = {"ok": False, "fault": "NO_CHAPTER", "detail": "详情页无章节"}
    assert core.judge(rec, spec) == ("FAIL", "详情页无章节")


def test_record_reason_digs_into_deep_episodes():
    rec = {"ok": False, "check": {"episodes": [{"ok": False,
                                                "error": "首分片不是可识别的媒体容器"}]}}
    assert core._record_reason(rec) == "首分片不是可识别的媒体容器"


def test_record_reason_digs_into_deep_chapters():
    rec = {"ok": False, "check": {"chapters": [{"ok": False, "reason": "图片全部 404"}]}}
    assert core._record_reason(rec) == "图片全部 404"


def test_record_reason_prefers_top_level_detail():
    assert core._record_reason({"detail": "上层说明", "check": {"error": "下层"}}) == "上层说明"


# --------------------------------------------------------------------------- #
def test_markdown_report_contains_table(tmp_path, monkeypatch):
    monkeypatch.setattr(core, "REPORTS_DIR", tmp_path)
    records = [
        {"source_id": "a", "type": "novel", "verdict": "OK", "elapsed": 1.0,
         "detail": "", "stages": {"content": {"stage": "content", "verdict": "OK", "ok": True}}},
        {"source_id": "b", "type": "video", "verdict": "WARN", "elapsed": 2.0,
         "detail": "站点侧占位图",
         "stages": {"deep": {"stage": "deep", "verdict": "WARN",
                             "verdict_reason": "站点侧占位图"}}},
        {"source_id": "c", "type": "comic", "verdict": "FAIL", "elapsed": 3.0,
         "detail": "无章节",
         "stages": {"content": {"stage": "content", "verdict": "FAIL",
                                "fault": "NO_CHAPTER", "detail": "详情页无章节"}}},
    ]
    path = core.write_markdown(records, "20260101-000000", ["content"])
    text = path.read_text(encoding="utf-8")
    assert "| 源 | 类型 | 结论 | 耗时 | 说明 |" in text
    assert "已知站点侧" in text and "失败（需要看配置/框架）" in text
    assert "| a | novel | ✅ OK" in text


def test_pick_sources_warns_on_unregistered(capsys):
    reg = {"a": {"type": "novel"}}
    picked = core.pick_sources(reg, ["a", "ghost-source"], None)
    assert picked == ["a"]
    assert "ghost-source" in capsys.readouterr().out
