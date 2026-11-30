# -*- mode: python ; coding: utf-8 -*-
"""PokemonSleepFriend.exe 的打包脚本。

    python -m PyInstaller --noconfirm --clean PokemonSleepFriend.spec

两个必须自己处理的坑（都实测过）：

1. PyInstaller 会从依赖包里顺手收一份 VC 运行库，那份比 onnxruntime 要求的旧，
   导入 onnxruntime 时不是「DLL 初始化例程失败」就是直接段错误。这里换成
   System32 里的版本。
2. onnxruntime 的 pybind 模块按文件名找 onnxruntime.dll，而 Windows 11 的
   System32 里自带同名 dll（Windows ML 用），会先命中那份导致版本错配。
   hook_ort.py 用绝对路径先把自带的 dll 装进进程，再让 pybind 去找。
"""

import os

from PyInstaller.utils.hooks import collect_all

SYS32 = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32")

# 这些 dll 用系统里的新版，不依赖包里的旧版
VCRUNTIME = {
    "msvcp140.dll",
    "msvcp140_1.dll",
    "msvcp140_2.dll",
    "vcruntime140.dll",
    "vcruntime140_1.dll",
    "concrt140.dll",
}

datas = [("templates", "templates"), ("assets", "assets")]
binaries = []
hiddenimports = []
ret = collect_all("rapidocr_onnxruntime")
datas += ret[0]
binaries += ret[1]
hiddenimports += ret[2]
# onnxruntime 交给官方 hook 收，collect_all 会重复收一份 dll

# 初始好友代码清单：首次运行时复制到 exe 旁边的 data/ 下
datas += [("data/codes.json", "data")]

a = Analysis(
    ["app.py"],
    pathex=[],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=["hook_ort.py"],
    excludes=["matplotlib", "PyQt5", "PySide6", "tkinter", "notebook", "pytest"],
    noarchive=False,
    optimize=0,
)

_replaced = []
for i, (dest, src, ty) in enumerate(a.binaries):
    name = os.path.basename(dest).lower()
    if name in VCRUNTIME:
        sysver = os.path.join(SYS32, os.path.basename(dest))
        if os.path.exists(sysver):
            _replaced.append(os.path.basename(dest))
            a.binaries[i] = (dest, sysver, ty)
print(f"[spec] VC 运行库换成系统版本：{', '.join(_replaced) or '无'}")

pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name="PokemonSleepFriend",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=True,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)
