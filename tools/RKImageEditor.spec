from pathlib import Path

tools = Path(SPECPATH)
app = tools.parent / "app"

a = Analysis(
    [str(app / 'rk_app_entry.py')],
    pathex=[str(app), str(app / 'ui_libs')],
    binaries=[],
    datas=[],
    hiddenimports=['PySide6.QtTest'],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=['torch', 'torchvision', 'torchaudio', 'spandrel', 'tkinter', '_tkinter', 'PyQt5', 'PyQt6', 'PySide2', 'scipy', 'pandas', 'matplotlib', 'IPython', 'cv2', 'transformers', 'pytest'],
    noarchive=False,
    optimize=0,
)
# Qt uses the Windows ICU API. Never bundle similarly named Poppler ICU DLLs.
a.binaries=[item for item in a.binaries if item[0].lower() not in ('icuuc.dll','icudt78.dll')]
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name='RK图像编辑器',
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
    version=str(tools / 'windows-version.txt'),
    icon=[str(app / 'assets/app.ico')],
)
coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name='RK图像编辑器',
)
