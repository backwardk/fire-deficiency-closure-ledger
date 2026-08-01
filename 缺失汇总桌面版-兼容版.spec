# -*- mode: python ; coding: utf-8 -*-


from PyInstaller.utils.hooks import collect_submodules


a = Analysis(
    ['app.py'],
    pathex=[],
    binaries=[],
    datas=[
        ('static', 'static'),
        ('installer/desktop-mode.json', '.'),
    ],
    # 显式收集密码哈希模块，避免冻结版首次启动因缺少 argon2 而退出。
    hiddenimports=['webview', 'argon2', *collect_submodules("argon2")],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=['PyQt5', 'PyQt6', 'PySide2', 'PySide6', 'cefpython3'],
    noarchive=False,
    optimize=0,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name='消防缺失闭环台账',
    icon='installer/app-icon.ico',
    version='installer/version-info.txt',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name='消防缺失闭环台账',
)
