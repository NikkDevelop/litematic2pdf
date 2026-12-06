# -*- mode: python ; coding: utf-8 -*-

import os

import tkinterdnd2

# tkdnd is the Tcl/Tk extension behind drag and drop; PyInstaller cannot see
# it on its own, so copy every file of the package verbatim.
_dnd_files = []
_dnd_dir = os.path.join(os.path.dirname(tkinterdnd2.__file__), 'tkdnd')
for _root, _dirs, _names in os.walk(_dnd_dir):
    for _name in _names:
        _src = os.path.join(_root, _name)
        _rel = os.path.join('tkinterdnd2', 'tkdnd',
                            os.path.relpath(_src, _dnd_dir))
        _dnd_files.append((_src, os.path.dirname(_rel)))

a = Analysis(
    ['guide.py'],
    pathex=['src'],
    binaries=[],
    datas=[('textures', 'textures'), ('villager_house.litematic', '.'),
           ('lantern.png', '.'), ('Campfire.png', '.')] + _dnd_files,
    hiddenimports=['tkinterdnd2'],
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
    name='litematic2pdf',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)
