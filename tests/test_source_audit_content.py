# -*- coding: utf-8 -*-
"""tools/source_audit.py 的 content 阶段离线单测。

为什么要测：巡检的 `content` 阶段是"源到底能不能打开内容"的唯一判据，
小说要看字符数、漫画要看图 + 首张字节、视频要看流 + `#EXTM3U`。
这里用假 Runtime（鸭子类型：只要有 .content / .http）把四条分支和三个
故障码锁住，避免以后改判据时把"页面能开但内容空"又算成 OK。
"""
from __future__ import annotations

import os
import sys
from types import SimpleNamespace

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import pytest  # noqa: E402

from tools.source_audit import audit_content  # noqa: E402


def _src(kind: str) -> SimpleNamespace:
    """最小 source 替身：audit_content 只读 content_type 与 transports().headers。"""
    return SimpleNamespace(
        content_type=kind,
        transports=lambda: {"headers": {"User-Agent": "UA-TEST"}},
    )


def _detail(*chapters):
    return SimpleNamespace(
        title="T",
        chapters=[SimpleNamespace(title=t, url=u) for t, u in chapters],
        cover="", summary="",
    )


class _Http:
    def __init__(self, status=206, body=b"x" * 4096, ctype="image/webp", err=""):
        self.status = status
        self.body = body
        self.ctype = ctype
        self.err = err
        self.calls: list[dict] = []

    def fetch(self, url, headers=None, max_body=4096, **_kw):
        self.calls.append({"url": url, "headers": dict(headers or {})})
        return SimpleNamespace(
            ok=True, status=self.status, body=self.body[:max_body],
            content_type=self.ctype, error=self.err,
        )


class _Content:
    def __init__(self, text="", imgs=None, stream="", exc=None):
        self.text = text
        self.imgs = imgs if imgs is not None else []
        self.stream = stream
        self.exc = exc

    def _maybe_raise(self):
        if self.exc:
            raise self.exc

    def fetch_chapter(self, source, url, use_cache=True):
        self._maybe_raise()
        return self.text

    def fetch_comic_pages(self, source, url, use_cache=True, **_kw):
        self._maybe_raise()
        return self.imgs

    def fetch_video_episode(self, source, url, **_kw):
        self._maybe_raise()
        return self.stream


def _rt(content, http):
    return SimpleNamespace(content=content, http=http)


# --------------------------------------------------------------------------- #
# 小说
# --------------------------------------------------------------------------- #
def test_novel_ok_records_chars():
    rt = _rt(_Content(text="正文" * 200), _Http())
    res = audit_content(_src("novel"), rt, _detail(("第1章", "https://n/1.html")))
    assert res["ok"] is True
    assert res["chars"] == 400
    assert res["fault"] == ""


def test_novel_short_text_is_failure():
    rt = _rt(_Content(text="太短"), _Http())
    res = audit_content(_src("novel"), rt, _detail(("第1章", "https://n/1.html")))
    assert res["ok"] is False
    assert res["fault"] == "SHORT_TEXT"
    assert "字符" in res["detail"]


def test_novel_falls_through_to_second_chapter():
    """首章是 VIP/试读（空正文）时，第二章能读就算 OK。"""
    class _C(_Content):
        def __init__(self):
            super().__init__()
            self.n = 0

        def fetch_chapter(self, source, url, use_cache=True):
            self.n += 1
            return "" if self.n == 1 else "正文" * 150

    res = audit_content(_src("novel"), _rt(_C(), _Http()),
                        _detail(("第1章", "https://n/1.html"), ("第2章", "https://n/2.html")))
    assert res["ok"] is True and res["chars"] == 300


def test_no_chapters_is_failure():
    res = audit_content(_src("novel"), _rt(_Content(text="x"), _Http()), _detail())
    assert res["ok"] is False and res["fault"] == "NO_CHAPTER"


def test_detail_missing_is_failure():
    res = audit_content(_src("novel"), _rt(_Content(text="x"), _Http()), None)
    assert res["ok"] is False and res["fault"] == "NO_DETAIL"


# --------------------------------------------------------------------------- #
# 漫画
# --------------------------------------------------------------------------- #
def test_comic_probes_first_image_with_ua_and_range():
    http = _Http(status=206, body=b"RIFF" + b"\0" * 4000)
    rt = _rt(_Content(imgs=["https://i/1.webp", "https://i/2.webp"]), http)
    res = audit_content(_src("comic"), rt, _detail(("第1话", "https://c/1.html")))
    assert res["ok"] is True
    assert res["images"] == 2
    sent = http.calls[0]["headers"]
    # 不带 UA / Range 会被图片 CDN 当盗链 403，这两条是硬要求
    assert sent["User-Agent"] == "UA-TEST"
    assert sent["Range"].startswith("bytes=0-")
    assert sent["Referer"] == "https://c/1.html"


def test_comic_inline_base64_image_counts_as_ok():
    big = "data:image/jpeg;base64," + "A" * 4096
    res = audit_content(_src("comic"), _rt(_Content(imgs=[big]), _Http()),
                        _detail(("第1话", "https://c/1.html")))
    assert res["ok"] is True
    assert res["image_probe"]["inline"] is True


def test_comic_empty_list_is_failure():
    res = audit_content(_src("comic"), _rt(_Content(imgs=[]), _Http()),
                        _detail(("第1话", "https://c/1.html")))
    assert res["ok"] is False and res["fault"] == "IMAGE_EMPTY"


def test_comic_image_403_is_unreachable():
    res = audit_content(_src("comic"),
                        _rt(_Content(imgs=["https://i/1.webp"]), _Http(status=403)),
                        _detail(("第1话", "https://c/1.html")))
    assert res["ok"] is False and res["fault"] == "IMAGE_UNREACHABLE"


def test_comic_falls_back_to_next_image_when_first_is_dead():
    """首图死了（CDN 清理旧图）但后续图能取到 → 源仍算可用。"""

    class _PerUrlHttp(_Http):
        def fetch(self, url, headers=None, max_body=4096, **_kw):
            self.calls.append({"url": url, "headers": dict(headers or {})})
            status = 404 if url.endswith("/1.webp") else 206
            body = (b"<html>gone</html>" if status == 404 else b"RIFF" + b"\0" * 4096)
            return SimpleNamespace(ok=True, status=status, body=body[:max_body],
                                   content_type="text/html" if status == 404 else "image/webp",
                                   error="")

    http = _PerUrlHttp()
    res = audit_content(_src("comic"),
                        _rt(_Content(imgs=["https://i/1.webp", "https://i/2.webp"]), http),
                        _detail(("第1话", "https://c/1.html")))
    assert res["ok"] is True
    assert res["image_probe"]["index"] == 1
    assert len(http.calls) == 2  # 第 1 张失败后才探第 2 张


# --------------------------------------------------------------------------- #
# 视频
# --------------------------------------------------------------------------- #
def test_video_m3u8_ok_requires_extm3u_header():
    http = _Http(status=200, body=b"#EXTM3U\n#EXT-X-STREAM-INF:BANDWIDTH=800000\n",
                 ctype="application/vnd.apple.mpegurl")
    rt = _rt(_Content(stream="https://v/1.m3u8"), http)
    res = audit_content(_src("video"), rt, _detail(("第1集", "https://v/e1.html")))
    assert res["ok"] is True
    assert res["stream_probe"]["m3u8_header"] is True


def test_video_m3u8_without_header_is_failure():
    http = _Http(status=200, body=b"<html>error</html>", ctype="text/html")
    res = audit_content(_src("video"), _rt(_Content(stream="https://v/1.m3u8"), http),
                        _detail(("第1集", "https://v/e1.html")))
    assert res["ok"] is False and res["fault"] == "STREAM_UNREACHABLE"


def test_video_404_is_failure():
    res = audit_content(_src("video"),
                        _rt(_Content(stream="https://v/1.mp4"), _Http(status=404)),
                        _detail(("第1集", "https://v/e1.html")))
    assert res["ok"] is False and res["fault"] == "STREAM_UNREACHABLE"
    assert res["stream_probe"]["status"] == 404


def test_video_empty_stream_is_failure():
    res = audit_content(_src("video"), _rt(_Content(stream=""), _Http()),
                        _detail(("第1集", "https://v/e1.html")))
    assert res["ok"] is False and res["fault"] == "STREAM_EMPTY"


def test_video_placeholder_image_is_not_playable():
    """播放地址 302 到一张 PNG 占位图（rouvideo 现场）→ 必须判失败。"""
    http = _Http(status=200, body=b"\x89PNG\r\n\x1a\n" + b"\0" * 4096, ctype="image/png")
    res = audit_content(_src("video"),
                        _rt(_Content(stream="https://rou.example/api/hls/abc"), http),
                        _detail(("第1集", "https://rou.example/v/abc")))
    assert res["ok"] is False and res["fault"] == "STREAM_UNREACHABLE"
    assert "不是可播放媒体流" in res["stream_probe"]["rejected"]


def test_video_direct_mp4_with_ftyp_is_ok():
    body = b"\x00\x00\x00\x18ftypmp42" + b"\0" * 4096
    res = audit_content(_src("video"),
                        _rt(_Content(stream="https://v/a.mp4"),
                            _Http(status=206, body=body, ctype="video/mp4")),
                        _detail(("第1集", "https://v/e1.html")))
    assert res["ok"] is True
    assert res["stream_probe"]["media_type_ok"] is True


def test_video_exception_is_classified():
    rt = _rt(_Content(exc=RuntimeError("boom")), _Http())
    res = audit_content(_src("video"), rt, _detail(("第1集", "https://v/e1.html")))
    assert res["ok"] is False
    assert res["fault"] == "EXCEPTION"


if __name__ == "__main__":
    sys.exit(pytest.main([__file__, "-q"]))
