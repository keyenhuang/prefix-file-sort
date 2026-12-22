# -*- mode: python ; coding: utf-8 -*-

import os
from PyInstaller.utils.hooks import collect_all

block_cipher = None

datas = []
binaries = []
hiddenimports = [
    'prefix_file_sort',
    'prefix_file_sort.cli',
    'prefix_file_sort.core',
    'prefix_file_sort.i18n',
    'prefix_file_sort.main',
    'prefix_file_sort.themes',
]

# Collect full package assets/binaries for GUI dependencies
for pkg in ('customtkinter', 'tkinterdnd2'):
    try:
        pkg_datas, pkg_binaries, pkg_hidden = collect_all(pkg)
        datas.extend(pkg_datas)
        binaries.extend(pkg_binaries)
        hiddenimports.extend(pkg_hidden)
    except Exception:
        hiddenimports.append(pkg)

# Detect icon file BEFORE Analysis so it is bundled into datas
icon_file = None
for name in ('app.ico', 'icon.ico', 'prefix_file_sort.ico'):
    if os.path.exists(name):
        icon_file = name
        datas.append((name, '.'))
        break

a = Analysis(
    ['src/prefix_file_sort/__main__.py'],
    pathex=['src'],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[],
    win_no_prefer_redirects=False,
    win_private_assemblies=False,
    cipher=block_cipher,
    noarchive=False,
)

pyz = PYZ(a.pure, a.zipped_data, cipher=block_cipher)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name='prefix-file-sort',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    console=False,  # No console window
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=icon_file,
)

coll = COLLECT(
    exe,
    a.binaries,
    a.zipfiles,
    a.datas,
    strip=False,
    upx=True,
    upx_exclude=[],
    name='prefix-file-sort',
)
