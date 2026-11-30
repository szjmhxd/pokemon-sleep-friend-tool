"""运行时钩子：让打包进来的 onnxruntime.dll 先被加载。

Windows 11 的 System32 里自带一份 onnxruntime.dll（给 Windows ML 用）。
onnxruntime 的 pybind 模块按名字找 onnxruntime.dll，一旦先命中 System32 那份，
版本对不上，导入时不是初始化失败就是直接段错误。
这里用绝对路径把自带的 dll 先装进进程，后面按名字查找就会命中这一份。
"""

import ctypes
import os
import sys


def _bootstrap() -> None:
    if not getattr(sys, "frozen", False):
        return
    base = getattr(sys, "_MEIPASS", None) or os.path.dirname(sys.executable)
    cands = [
        os.path.join(base, "onnxruntime", "capi", "onnxruntime.dll"),
        os.path.join(base, "onnxruntime.dll"),
    ]
    try:
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k32.LoadLibraryW.restype = ctypes.c_void_p
        for dll in cands:
            if os.path.exists(dll):
                h = k32.LoadLibraryW(dll)
                if h:
                    break
    except Exception:  # 钩子绝不因为环境差异失败
        pass

    # provider / 依赖 dll 也放在同一目录，登记一次省得再找
    for d in (os.path.join(base, "onnxruntime", "capi"), base):
        if os.path.isdir(d):
            try:
                os.add_dll_directory(d)
            except (AttributeError, OSError):
                pass


_bootstrap()
