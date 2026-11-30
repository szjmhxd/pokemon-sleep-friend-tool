"""给 docs/ 里的截图打码：他人昵称、自己的研究者代碼、二维码。

截图原始分辨率 760x1654，脚本里统一用 view 坐标（500x1088）写区域，
和 psleep.py 的坐标系一致。文字区域是量出来写死的（OCR 定位过一次），
二维码位置自动检测（找纯黑像素的外接框），换图也不会偏。

用法：
    python mask_docs.py            # 就地打码，原图备份到 docs/.orig/
    python mask_docs.py --restore  # 从 docs/.orig/ 还原
"""

from __future__ import annotations

import os
import shutil
import sys

import numpy as np
from PIL import Image

HERE = os.path.dirname(os.path.abspath(__file__))
DOCS = os.path.join(HERE, "docs")
ORIG = os.path.join(DOCS, ".orig")

VIEW_W, VIEW_H = 500, 1088
BLOCK = 14  # 文字马赛克块边长（原生像素）
QR_BLOCK = 44  # 二维码用大块，块数少于码本身的行列数，结构彻底消失


def v2n(box, size):
    """view 坐标 → 原生像素。"""
    w, h = size
    sx, sy = w / VIEW_W, h / VIEW_H
    x0, y0, x1, y1 = box
    return (
        max(0, round(x0 * sx)),
        max(0, round(y0 * sy)),
        min(w, round(x1 * sx)),
        min(h, round(y1 * sy)),
    )


# 文件名 → (要遮蔽的文字区域, 二维码搜索窗口)
# 文字区域坐标是 OCR 量出来的实际字框，各扩 6 个 view 像素。
MASKS = {
    "01-friend-list-7days.png": {
        "text": [
            (126, 236, 300, 266),  # 紅蓮鎧騎bot
            (126, 349, 300, 384),  # 谜拟Q粉丝
            (126, 467, 300, 501),  # 武田晴海
            (126, 583, 300, 619),  # 策略&小蘿
            (126, 700, 300, 736),  # June*Ou
            (126, 822, 300, 852),  # 雪堆被乐化了
            (126, 935, 300, 969),  # luke
        ],
    },
    "02-community.png": {
        "text": [
            (125, 618, 260, 654),  # 羽白
            (125, 744, 260, 780),  # 鴛鴦劫
            (125, 871, 260, 903),  # R7CKB
        ],
    },
    "03-add-friend-page.png": {
        "text": [(60, 476, 330, 513)],  # 1280-7564-4597
        "qr": (120, 160, 400, 420),
    },
    "04-search-result.png": {
        "text": [(142, 530, 300, 570)],  # Chellough
        "qr": (120, 160, 400, 415),
    },
    "05-sent.png": {
        "qr": (120, 160, 400, 380),
    },
}


def qr_box(im: Image.Image, window) -> tuple[int, int, int, int] | None:
    """在窗口里找二维码：纯黑像素的外接框，外扩 10 个原生像素。"""
    x0, y0, x1, y1 = v2n(window, im.size)
    a = np.asarray(im.crop((x0, y0, x1, y1)).convert("L"))
    dark = a < 100
    if dark.sum() < 500:
        return None
    ys, xs = np.where(dark)
    return (
        max(0, x0 + int(xs.min()) - 10),
        max(0, y0 + int(ys.min()) - 10),
        min(im.size[0], x0 + int(xs.max()) + 10),
        min(im.size[1], y0 + int(ys.max()) + 10),
    )


def mosaic(im: Image.Image, box, block: int = BLOCK) -> None:
    """糊成马赛克：缩到 block 像素一格再放大，信息不可逆。"""
    x0, y0, x1, y1 = box
    if x1 - x0 < 4 or y1 - y0 < 4:
        return
    nw = max(1, (x1 - x0) // block)
    nh = max(1, (y1 - y0) // block)
    reg = im.crop(box).resize((nw, nh), Image.BILINEAR)
    im.paste(reg.resize((x1 - x0, y1 - y0), Image.NEAREST), (x0, y0))


def backup(name: str) -> None:
    os.makedirs(ORIG, exist_ok=True)
    src, dst = os.path.join(DOCS, name), os.path.join(ORIG, name)
    if os.path.exists(src) and not os.path.exists(dst):
        shutil.copy2(src, dst)


def restore() -> int:
    if not os.path.isdir(ORIG):
        return 0
    n = 0
    for name in os.listdir(ORIG):
        if name.endswith(".png"):
            shutil.copy2(os.path.join(ORIG, name), os.path.join(DOCS, name))
            print(f"还原 {name}")
            n += 1
    return n


def main() -> None:
    if "--restore" in sys.argv:
        print(f"还原了 {restore()} 张")
        return

    for name, spec in MASKS.items():
        path = os.path.join(DOCS, name)
        if not os.path.exists(path):
            print(f"跳过（不存在）{name}")
            continue
        backup(name)
        im = Image.open(path).convert("RGB")
        for b in spec.get("text", []):
            mosaic(im, v2n(b, im.size))
        if "qr" in spec:
            qb = qr_box(im, spec["qr"])
            if qb:
                mosaic(im, qb, QR_BLOCK)
                print(f"  二维码 {qb}")
            else:
                print("  没找到二维码，检查搜索窗口")
        im.save(path)
        print(f"打码 {name}")
    print("\n原图在 docs/.orig/，要还原：python mask_docs.py --restore")


if __name__ == "__main__":
    main()
