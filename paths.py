"""路径统一入口：区分「程序所在目录」和「打包进 exe 的只读资源」。

源码运行：两者都是项目目录。
PyInstaller 打包后：可执行文件所在目录用来放 config.json / data / shots
（用户要能看到、能备份），templates 优先用 exe 旁边的同名目录，没有就用打包进去的那份。
"""

from __future__ import annotations

import os
import sys

FROZEN = bool(getattr(sys, "frozen", False))

# 程序所在目录：源码运行时是 .py 所在目录，打包后是 exe 所在目录
BASE = os.path.dirname(sys.executable) if FROZEN else os.path.dirname(os.path.abspath(__file__))

# 只读资源目录：onefile 模式下 PyInstaller 解包到 _MEIPASS
_RES = getattr(sys, "_MEIPASS", BASE)


def templates_dir() -> str:
    """模板目录：exe 旁边有 templates 就用它（可自己重存模板），否则用内置的。"""
    beside = os.path.join(BASE, "templates")
    if FROZEN and os.path.isdir(beside):
        return beside
    return os.path.join(_RES, "templates")


def resource(*parts: str) -> str:
    """取打包进 exe 的只读文件（源码运行时就是项目目录里的相对路径）。"""
    return os.path.join(_RES, *parts)


def ensure_dirs() -> None:
    for d in ("data", "data/logs", "shots"):
        os.makedirs(os.path.join(BASE, d), exist_ok=True)


TPL_DIR = templates_dir()
DATA_DIR = os.path.join(BASE, "data")
SHOT_DIR = os.path.join(BASE, "shots")
CONFIG = os.path.join(BASE, "config.json")

ensure_dirs()
