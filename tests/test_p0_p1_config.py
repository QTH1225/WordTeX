"""Regression tests for P1 #6 hardening in `wordtex.config.download_and_install_math_font`."""

from __future__ import annotations

import email.message
import io
import os
import urllib.request
import urllib.response
from pathlib import Path
from typing import Dict, List, Optional, Tuple

import pytest

from wordtex import config

FONT_NAME = "Libertinus Math"
FONT_FILE = config.DOWNLOADABLE_MATH_FONTS[FONT_NAME][0]
VALID_FONT_BYTES = b"OTTO" + b"\x00" * 40000


@pytest.fixture
def font_dir(isolated_user_dirs, monkeypatch):
    monkeypatch.setenv("WINDIR", str(isolated_user_dirs))
    monkeypatch.setattr(config, "_INSTALLED_MATH_FONTS_STATE", {"fonts": None})

    def no_registry(*args):
        raise FileNotFoundError

    monkeypatch.setattr(config.winreg, "OpenKey", no_registry)
    fonts = isolated_user_dirs / "Fonts"
    fonts.mkdir()
    return fonts


def test_font_scan_ignores_partial_downloads_and_directories(font_dir):
    (font_dir / f".{FONT_FILE}.deadbeef.part").touch()
    (font_dir / "FiraMath-Regular.otf").mkdir()
    (font_dir / "STIXTwoMath-Regular.OTF").write_bytes(VALID_FONT_BYTES)

    installed = config.detect_installed_math_fonts(force_refresh=True)
    assert FONT_NAME not in installed and "Fira Math" not in installed
    assert "STIX Two Math" in installed


def test_font_scan_continues_after_permission_error(font_dir, monkeypatch):
    locked = font_dir / "FiraMath-Regular.otf"
    valid = font_dir / "STIXTwoMath-Regular.otf"
    valid.write_bytes(VALID_FONT_BYTES)
    real_is_file = Path.is_file

    def is_file(path):
        if path == locked:
            raise PermissionError(path)
        return real_is_file(path)

    monkeypatch.setattr(Path, "iterdir", lambda path: iter((locked, valid)) if path == font_dir else iter(()))
    monkeypatch.setattr(Path, "is_file", is_file)
    installed = config.detect_installed_math_fonts(force_refresh=True)
    assert "Fira Math" not in installed and "STIX Two Math" in installed


class _FakeResponse:
    def __init__(
        self,
        data: bytes,
        final_url: str,
        content_length: Optional[str] = None,
        remaining_length: Optional[int] = None,
        chunk_override: Optional[List[bytes]] = None,
    ) -> None:
        self._buf = io.BytesIO(data)
        self._chunks = list(chunk_override) if chunk_override is not None else None
        self._url = final_url
        self.headers: Dict[str, str] = {}
        if content_length is not None:
            self.headers["Content-Length"] = content_length
        self.length = remaining_length

    def geturl(self) -> str:
        return self._url

    def read(self, size: int = -1) -> bytes:
        if self._chunks is not None:
            return self._chunks.pop(0) if self._chunks else b""
        return self._buf.read(size)

    def __enter__(self) -> "_FakeResponse":
        return self

    def __exit__(self, *_args) -> None:
        self._buf.close()


def _make_redirect_opener(
    redirect_to: str,
    final_data: bytes = VALID_FONT_BYTES,
    visited: Optional[List[str]] = None,
):
    """Build a real urllib opener with a fake transport so `_HttpsOnlyRedirectHandler` executes."""
    seen = visited if visited is not None else []
    real_build_opener = urllib.request.build_opener

    class _Stream(io.BytesIO):
        def __init__(self, data: bytes, msg: str = "OK") -> None:
            super().__init__(data)
            self.msg = msg

    class _FakeTransport(urllib.request.BaseHandler):
        handler_order = 100

        def _handle(self, req: urllib.request.Request):
            seen.append(req.full_url)
            if len(seen) == 1:
                hdrs = email.message.Message()
                hdrs["Location"] = redirect_to
                fp = urllib.response.addinfourl(_Stream(b"", "Found"), hdrs, req.full_url, code=302)
                return self.parent.error("http", req, fp, 302, "Found", hdrs)
            hdrs = email.message.Message()
            hdrs["Content-Length"] = str(len(final_data))
            return urllib.response.addinfourl(_Stream(final_data, "OK"), hdrs, req.full_url, code=200)

        https_open = _handle
        http_open = _handle

    def _build_opener(*handlers):
        return real_build_opener(_FakeTransport(), *handlers)

    return _build_opener


def _stub_register(monkeypatch) -> List[Path]:
    registered: List[Path] = []
    monkeypatch.setattr(
        config,
        "_register_per_user_font_file",
        lambda dst, _reg, update_registry=True: registered.append(Path(dst)),
    )
    return registered


def test_download_rejects_truncated_content_length_with_valid_magic(tmp_path, monkeypatch):
    registered = _stub_register(monkeypatch)
    truncated = b"OTTO" + b"\x00" * 35000
    assert len(truncated) >= 32768
    dst = tmp_path / FONT_FILE
    dst.write_bytes(b"OLD_VALID")

    monkeypatch.setattr(
        config,
        "_open_https_url",
        lambda _req, timeout: _FakeResponse(
            truncated,
            "https://mirror.example.org/font.otf",
            content_length=str(len(truncated) + 4096),
            remaining_length=None,
        ),
    )

    ok, msg = config.download_and_install_math_font(
        FONT_NAME,
        dest_fonts_dir=tmp_path,
        update_registry=False,
        url_overrides=("https://mirror.example.org/font.otf",),
    )
    assert ok is False
    assert "incomplete" in msg.lower()
    assert dst.read_bytes() == b"OLD_VALID"
    assert registered == []
    assert not list(tmp_path.glob(".*.part"))


def test_download_rejects_oversized_body_when_content_length_mismatches(tmp_path, monkeypatch):
    registered = _stub_register(monkeypatch)
    monkeypatch.setattr(
        config,
        "_open_https_url",
        lambda _req, timeout: _FakeResponse(
            VALID_FONT_BYTES,
            "https://mirror.example.org/font.otf",
            content_length=str(len(VALID_FONT_BYTES) - 100),
        ),
    )

    ok, msg = config.download_and_install_math_font(
        FONT_NAME,
        dest_fonts_dir=tmp_path,
        update_registry=False,
        url_overrides=("https://mirror.example.org/font.otf",),
    )
    assert ok is False
    assert "incomplete" in msg.lower()
    assert not (tmp_path / FONT_FILE).exists()
    assert registered == []
    assert not list(tmp_path.glob(".*.part"))


def test_download_rejects_truncated_stream_via_resp_length(tmp_path, monkeypatch):
    registered = _stub_register(monkeypatch)
    monkeypatch.setattr(
        config,
        "_open_https_url",
        lambda _req, timeout: _FakeResponse(
            VALID_FONT_BYTES,
            "https://mirror.example.org/font.otf",
            content_length=None,
            remaining_length=128,
        ),
    )

    ok, msg = config.download_and_install_math_font(
        FONT_NAME,
        dest_fonts_dir=tmp_path,
        update_registry=False,
        url_overrides=("https://mirror.example.org/font.otf",),
    )
    assert ok is False
    assert "incomplete" in msg.lower()
    assert not (tmp_path / FONT_FILE).exists()
    assert registered == []
    assert not list(tmp_path.glob(".*.part"))


def test_download_rejects_non_https_redirect_before_connecting(tmp_path, monkeypatch):
    registered = _stub_register(monkeypatch)
    visited: List[str] = []
    monkeypatch.setattr(
        config.urllib.request,
        "build_opener",
        _make_redirect_opener("http://insecure.example.org/font.otf", visited=visited),
    )

    ok, msg = config.download_and_install_math_font(
        FONT_NAME,
        dest_fonts_dir=tmp_path,
        update_registry=False,
        url_overrides=("https://ctan.example.org/font.otf",),
    )
    assert ok is False
    assert "non-https" in msg.lower()
    assert visited == ["https://ctan.example.org/font.otf"]
    assert not (tmp_path / FONT_FILE).exists()
    assert registered == []
    assert not list(tmp_path.glob(".*.part"))


def test_download_allows_cross_host_https_redirect(tmp_path, monkeypatch):
    registered = _stub_register(monkeypatch)
    visited: List[str] = []
    monkeypatch.setattr(
        config.urllib.request,
        "build_opener",
        _make_redirect_opener("https://other-mirror.example.net/LibertinusMath-Regular.otf", visited=visited),
    )

    ok, _msg = config.download_and_install_math_font(
        FONT_NAME,
        dest_fonts_dir=tmp_path,
        update_registry=False,
        url_overrides=("https://ctan.example.org/font.otf",),
    )
    assert ok is True
    assert visited == [
        "https://ctan.example.org/font.otf",
        "https://other-mirror.example.net/LibertinusMath-Regular.otf",
    ]
    assert (tmp_path / FONT_FILE).read_bytes() == VALID_FONT_BYTES
    assert registered == [tmp_path / FONT_FILE]


def test_download_rejects_untrusted_final_url_from_response(tmp_path, monkeypatch):
    _stub_register(monkeypatch)
    monkeypatch.setattr(
        config,
        "_open_https_url",
        lambda _req, timeout: _FakeResponse(
            VALID_FONT_BYTES,
            "http://downgraded.example.org/font.otf",
            content_length=str(len(VALID_FONT_BYTES)),
        ),
    )

    ok, msg = config.download_and_install_math_font(
        FONT_NAME,
        dest_fonts_dir=tmp_path,
        update_registry=False,
        url_overrides=("https://ctan.example.org/font.otf",),
    )
    assert ok is False
    assert "non-https" in msg.lower()
    assert not (tmp_path / FONT_FILE).exists()


def test_download_rejects_file_exceeding_max_cap_by_header_and_stream(tmp_path, monkeypatch):
    registered = _stub_register(monkeypatch)
    monkeypatch.setattr(config, "_MAX_FONT_BYTES", 65536)

    # 1. Content-Length over cap must fail before reading any chunk
    resp_cl = _FakeResponse(
        VALID_FONT_BYTES,
        "https://mirror.example.org/font.otf",
        content_length="65537",
    )
    read_called = []
    real_read = resp_cl.read
    resp_cl.read = lambda n=-1: (read_called.append(n), real_read(n))[1]
    monkeypatch.setattr(config, "_open_https_url", lambda _req, timeout: resp_cl)

    ok_cl, msg_cl = config.download_and_install_math_font(
        FONT_NAME,
        dest_fonts_dir=tmp_path,
        update_registry=False,
        url_overrides=("https://mirror.example.org/font.otf",),
    )
    assert ok_cl is False
    assert "large" in msg_cl.lower()
    assert read_called == []

    # 2. Chunked stream (no Content-Length) exceeding cap must stop and unlink part file
    chunks = [b"OTTO" + b"\x00" * 32764, b"\x00" * 32768, b"\x00"]
    monkeypatch.setattr(
        config,
        "_open_https_url",
        lambda _req, timeout: _FakeResponse(
            b"",
            "https://mirror.example.org/font.otf",
            content_length=None,
            chunk_override=chunks,
        ),
    )

    ok_stream, msg_stream = config.download_and_install_math_font(
        FONT_NAME,
        dest_fonts_dir=tmp_path,
        update_registry=False,
        url_overrides=("https://mirror.example.org/font.otf",),
    )
    assert ok_stream is False
    assert "maximum size" in msg_stream.lower()
    assert not (tmp_path / FONT_FILE).exists()
    assert registered == []
    assert not list(tmp_path.glob(".*.part"))


@pytest.mark.parametrize("exc_cls", [PermissionError, OSError])
def test_download_retries_replace_on_transient_lock(tmp_path, monkeypatch, exc_cls):
    registered = _stub_register(monkeypatch)
    monkeypatch.setattr(config, "_IO_RETRY_DELAYS", (0.0, 0.0, 0.0))
    monkeypatch.setattr(
        config,
        "_open_https_url",
        lambda _req, timeout: _FakeResponse(
            VALID_FONT_BYTES,
            "https://mirror.example.org/font.otf",
            content_length=str(len(VALID_FONT_BYTES)),
        ),
    )

    real_replace = os.replace
    attempts = []

    def _flaky_replace(src: str, dst: str) -> None:
        attempts.append(1)
        if len(attempts) <= 2:
            raise exc_cls("temporarily locked by antivirus")
        real_replace(src, dst)

    monkeypatch.setattr(config.os, "replace", _flaky_replace)
    ok, _msg = config.download_and_install_math_font(
        FONT_NAME,
        dest_fonts_dir=tmp_path,
        update_registry=False,
        url_overrides=("https://mirror.example.org/font.otf",),
    )
    assert ok is True
    assert len(attempts) == 3
    assert (tmp_path / FONT_FILE).read_bytes() == VALID_FONT_BYTES
    assert registered == [tmp_path / FONT_FILE]
    assert not list(tmp_path.glob(".*.part"))


def test_download_fails_and_cleans_part_when_replace_stays_locked(tmp_path, monkeypatch):
    registered = _stub_register(monkeypatch)
    monkeypatch.setattr(config, "_IO_RETRY_DELAYS", (0.0, 0.0))
    monkeypatch.setattr(
        config,
        "_open_https_url",
        lambda _req, timeout: _FakeResponse(
            VALID_FONT_BYTES,
            "https://mirror.example.org/font.otf",
            content_length=str(len(VALID_FONT_BYTES)),
        ),
    )
    monkeypatch.setattr(
        config.os,
        "replace",
        lambda _s, _d: (_ for _ in ()).throw(PermissionError("locked")),
    )

    ok, msg = config.download_and_install_math_font(
        FONT_NAME,
        dest_fonts_dir=tmp_path,
        update_registry=False,
        url_overrides=("https://mirror.example.org/font.otf",),
    )
    assert ok is False
    assert "locked" in msg.lower()
    assert not (tmp_path / FONT_FILE).exists()
    assert registered == []
    assert not list(tmp_path.glob(".*.part"))


def test_download_cleans_stale_part_files_only_for_target_font(tmp_path, monkeypatch):
    _stub_register(monkeypatch)
    stale = tmp_path / f".{FONT_FILE}.deadbeef.part"
    stale_other = tmp_path / ".FiraMath-Regular.otf.cafebabe.part"
    unrelated = tmp_path / f".{FONT_FILE}.keep"
    subdir_part = tmp_path / f".{FONT_FILE}.folder01.part"
    stale.write_bytes(b"stale")
    stale_other.write_bytes(b"other")
    unrelated.write_bytes(b"keep")
    subdir_part.mkdir()

    monkeypatch.setattr(
        config,
        "_open_https_url",
        lambda _req, timeout: _FakeResponse(
            VALID_FONT_BYTES,
            "https://mirror.example.org/font.otf",
            content_length=str(len(VALID_FONT_BYTES)),
        ),
    )

    progress: List[Tuple[int, int]] = []
    ok, _msg = config.download_and_install_math_font(
        FONT_NAME,
        dest_fonts_dir=tmp_path,
        update_registry=False,
        progress_cb=lambda done, total: progress.append((done, total)),
        url_overrides=("https://mirror.example.org/font.otf",),
    )
    assert ok is True
    assert not stale.exists()
    assert stale_other.exists()
    assert unrelated.exists()
    assert subdir_part.is_dir()
    assert progress and progress[-1] == (len(VALID_FONT_BYTES), len(VALID_FONT_BYTES))


def test_download_ignores_oserror_during_stale_part_cleanup(tmp_path, monkeypatch):
    _stub_register(monkeypatch)
    stale = tmp_path / f".{FONT_FILE}.locked01.part"
    stale.write_bytes(b"stale")
    real_unlink = Path.unlink

    def _fail_stale(self: Path, *args, **kwargs):
        if self == stale:
            raise PermissionError("busy")
        return real_unlink(self, *args, **kwargs)

    monkeypatch.setattr(Path, "unlink", _fail_stale)
    monkeypatch.setattr(
        config,
        "_open_https_url",
        lambda _req, timeout: _FakeResponse(
            VALID_FONT_BYTES,
            "https://mirror.example.org/font.otf",
            content_length=str(len(VALID_FONT_BYTES)),
        ),
    )

    ok, _msg = config.download_and_install_math_font(
        FONT_NAME,
        dest_fonts_dir=tmp_path,
        update_registry=False,
        url_overrides=("https://mirror.example.org/font.otf",),
    )
    assert ok is True
    assert (tmp_path / FONT_FILE).read_bytes() == VALID_FONT_BYTES


def test_download_falls_back_to_second_mirror_after_incomplete_first(tmp_path, monkeypatch):
    registered = _stub_register(monkeypatch)
    calls: List[str] = []

    def _open(req: urllib.request.Request, timeout: float):
        calls.append(req.full_url)
        if len(calls) == 1:
            return _FakeResponse(
                b"OTTO" + b"\x00" * 35000,
                req.full_url,
                content_length="40000",
            )
        return _FakeResponse(
            VALID_FONT_BYTES,
            req.full_url,
            content_length=str(len(VALID_FONT_BYTES)),
        )

    monkeypatch.setattr(config, "_open_https_url", _open)
    ok, _msg = config.download_and_install_math_font(
        FONT_NAME,
        dest_fonts_dir=tmp_path,
        update_registry=False,
        url_overrides=("https://mirror1.example.org/font.otf", "https://mirror2.example.org/font.otf"),
    )
    assert ok is True
    assert calls == ["https://mirror1.example.org/font.otf", "https://mirror2.example.org/font.otf"]
    assert (tmp_path / FONT_FILE).read_bytes() == VALID_FONT_BYTES
    assert registered == [tmp_path / FONT_FILE]
