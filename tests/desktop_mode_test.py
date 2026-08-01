from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace
from unittest import mock


ROOT = Path(__file__).resolve().parents[1]
TEST_ROOT = Path(tempfile.mkdtemp(prefix="missing-summary-desktop-"))
os.environ["MISSING_SUMMARY_DATA_DIR"] = str(TEST_ROOT / "data")
os.environ["NO_BROWSER"] = "1"
sys.path.insert(0, str(ROOT))

import app  # noqa: E402


def test_mode_switch() -> None:
    with mock.patch.dict(os.environ, {}, clear=False):
        os.environ.pop("UI_MODE", None)
        assert app.desktop_ui_requested() is True
        os.environ["UI_MODE"] = "browser"
        assert app.desktop_ui_requested() is False
        os.environ["UI_MODE"] = "0"
        assert app.desktop_ui_requested() is False
        os.environ["UI_MODE"] = "desktop"
        assert app.desktop_ui_requested() is True


def test_desktop_window_success() -> None:
    calls: dict[str, object] = {}

    def create_window(title: str, url: str, **options: object) -> object:
        calls["title"] = title
        calls["url"] = url
        calls["options"] = options
        return object()

    def start(**options: object) -> None:
        calls["start"] = options

    fake_webview = SimpleNamespace(create_window=create_window, start=start, settings={})
    with mock.patch.dict(sys.modules, {"webview": fake_webview}):
        assert app.run_desktop_window("http://127.0.0.1:8765") is True
    assert calls["url"] == "http://127.0.0.1:8765"
    assert str(calls["title"]).startswith("消防缺失闭环台账")
    assert calls["start"]["gui"] == "edgechromium"  # type: ignore[index]
    assert calls["start"]["private_mode"] is False  # type: ignore[index]
    assert fake_webview.settings["ALLOW_DOWNLOADS"] is True


def test_desktop_window_fallback() -> None:
    def failed_start(**options: object) -> None:
        raise RuntimeError("模拟WebView2不可用")

    fake_webview = SimpleNamespace(
        create_window=lambda *args, **kwargs: object(),
        start=failed_start,
    )
    with mock.patch.dict(sys.modules, {"webview": fake_webview}):
        assert app.run_desktop_window("http://127.0.0.1:8765") is False
    assert (app.LOG_DIR / "desktop-ui-error.log").is_file()


def main() -> None:
    app.ensure_dirs()
    test_mode_switch()
    test_desktop_window_success()
    test_desktop_window_fallback()
    print("DESKTOP_MODE_OK")


if __name__ == "__main__":
    main()
