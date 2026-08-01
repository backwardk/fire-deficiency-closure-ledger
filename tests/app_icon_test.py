from __future__ import annotations

import re
from pathlib import Path

from PIL import Image


ROOT = Path(__file__).resolve().parents[1]
EXPECTED_SIZES = {(16, 16), (20, 20), (24, 24), (32, 32), (40, 40), (48, 48), (64, 64), (128, 128), (256, 256)}


def main() -> None:
    ico_path = ROOT / "installer" / "app-icon.ico"
    svg_path = ROOT / "installer" / "app-icon.svg"
    preview_path = ROOT / "installer" / "app-icon-preview.png"
    static_svg = ROOT / "static" / "app-icon.svg"
    static_png = ROOT / "static" / "app-icon-128.png"

    for path in (ico_path, svg_path, preview_path, static_svg, static_png):
        assert path.is_file(), f"缺少图标文件：{path}"

    with Image.open(ico_path) as icon:
        assert icon.format == "ICO"
        assert set(icon.info.get("sizes", set())) == EXPECTED_SIZES
        assert icon.mode == "RGBA"

    with Image.open(preview_path) as preview:
        assert preview.size == (1024, 1024) and preview.mode == "RGBA"
        assert preview.getpixel((0, 0))[3] == 0
        # 主轮廓必须足够饱满，避免Windows任务栏缩小后只剩细线。
        alpha = preview.getchannel("A")
        visible_pixels = sum(1 for value in alpha.get_flattened_data() if value > 32)
        assert visible_pixels / (1024 * 1024) > 0.55

    svg = svg_path.read_text(encoding="utf-8")
    assert svg == static_svg.read_text(encoding="utf-8")
    assert 'viewBox="0 0 1024 1024"' in svg
    assert all(color in svg for color in ("#34243D", "#74428A", "#A44787", "#FFFFFF"))
    assert not re.search(r"""(?:href|src)=["'](?:https?|data):""", svg, re.I), "图标不得引用外部或内嵌网络资源"

    html = (ROOT / "static" / "index.html").read_text(encoding="utf-8")
    spec = (ROOT / "缺失汇总桌面版-兼容版.spec").read_text(encoding="utf-8")
    assert html.count('src="/static/app-icon.svg"') == 2
    assert 'rel="icon" type="image/svg+xml" href="/static/app-icon.svg"' in html
    assert "icon='installer/app-icon.ico'" in spec
    print("APP_ICON_0_4_7_OK")


if __name__ == "__main__":
    main()