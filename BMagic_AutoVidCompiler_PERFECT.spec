# -*- mode: python ; coding: utf-8 -*-
import os
import shutil

SPEC_DIR = os.path.abspath(SPECPATH)

datas = []
for folder in ('icons', 'Music', 'Intros', 'creator_pack'):
    full_path = os.path.join(SPEC_DIR, folder)
    if os.path.isdir(full_path):
        datas.append((folder, folder))

binaries = []
for tool in ('ffmpeg.exe', 'ffprobe.exe'):
    local_candidate = os.path.join(SPEC_DIR, 'ffmpeg', tool)
    if os.path.isfile(local_candidate):
        binaries.append((local_candidate, 'ffmpeg'))
    else:
        found = shutil.which(os.path.splitext(tool)[0])
        if found and os.path.isfile(found):
            binaries.append((found, 'ffmpeg'))

icon_path = os.path.join(SPEC_DIR, 'icons', 'AutoVideoCompiler_icon.ico')
icon_arg = [icon_path] if os.path.isfile(icon_path) else None

a = Analysis(
    ['UOVidCompiler_GUI.py'],
    pathex=[SPEC_DIR],
    binaries=binaries,
    datas=datas,
    hiddenimports=[],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[],
    noarchive=False,
    optimize=0,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name='Auto_Video_Compiler',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=icon_arg,
)
