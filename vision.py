"""截图文字识别（OCR）

游戏界面是 Unity 自绘的，`uiautomator dump` 拿不到任何控件节点，所以
「这行好友叫什么、几天没登录」只能靠 OCR 读像素。

用法上只暴露三件事：
    read()        把一帧截图读成一串可定位的文字块
    find()        按正则或包含关系找其中一块
    tap_item()    点到那块文字上

坐标统一给视图坐标（500x1088），内部换算成物理像素。
"""

from __future__ import annotations

import re

import psleep as p

# OCR 会把繁体识别成简体，或者干脆认错字。统一在这里归一，
# 上层只写一种写法（简体）。
_NORM = str.maketrans(
    {
        "內": "内",
        "領": "领",
        "態": "态",
        "狀": "状",
        "熊": "态",  # 「狀態」常被读成「状熊」
        "單": "单",
        "軍": "单",  # 「名單」被读成「名軍」
        "碼": "码",
        "條": "条",
        "訊": "讯",
        "級": "级",
        "隣": "邻",
        "護": "护",
        "隨": "随",
        "機": "机",
        "遺": "遗",
        "傳": "传",
        "送": "送",
        "刪": "删",
        "從": "从",
        "關": "关",
        "閉": "闭",
        "確": "确",
        "認": "认",
        "：": ":",
    }
)

_engine = None


def engine():
    global _engine
    if _engine is None:
        from rapidocr_onnxruntime import RapidOCR

        _engine = RapidOCR()
    return _engine


def norm(text: str) -> str:
    return re.sub(r"\s+", "", text.translate(_NORM))


class Item:
    """一块识别出来的文字。坐标是物理像素。"""

    __slots__ = ("text", "norm", "cx", "cy", "score")

    def __init__(self, text: str, cx: float, cy: float, score: float):
        self.text = text
        self.norm = norm(text)
        self.cx = cx
        self.cy = cy
        self.score = score

    @property
    def vx(self) -> float:
        return self.cx * p.VIEW_W / p.NATIVE_W

    @property
    def vy(self) -> float:
        return self.cy * p.VIEW_H / p.NATIVE_H

    def __repr__(self):
        return f"<{self.text!r} view=({self.vx:.0f},{self.vy:.0f}) {self.score:.2f}>"


def read(s: p.Shot | None = None, save_fail: str | None = None) -> list[Item]:
    import numpy as np

    s = s or p.shot()
    out, _ = engine()(np.asarray(s.img.convert("RGB")))
    items: list[Item] = []
    for box, text, score in out or []:
        xs = [pt[0] for pt in box]
        ys = [pt[1] for pt in box]
        items.append(
            Item(text.strip(), sum(xs) / len(xs), sum(ys) / len(ys), float(score))
        )
    p.log(f"OCR 读到 {len(items)} 块文字")
    return items


def find(items: list[Item], *pats: str, min_score: float = 0.45) -> Item | None:
    """按顺序找第一个命中。pats 里可以用正则或普通字面量。"""
    for pat in pats:
        rx = re.compile(pat)
        for it in items:
            if it.score < min_score:
                continue
            if rx.search(it.norm) or rx.search(it.text):
                return it
    return None


def find_all(items: list[Item], *pats: str, min_score: float = 0.45) -> list[Item]:
    rx = re.compile("|".join(pats))
    return [it for it in items if it.score >= min_score and rx.search(it.norm)]


def tap_item(it: Item, what: str = "") -> None:
    p.tap(it.vx, it.vy, what=what or it.text)


def tap_text(pats, what: str = "", retries: int = 3, wait: float = 1.2) -> bool:
    """截图 -> OCR -> 点中第一个命中的文字。找不到就重试。"""
    import time

    for i in range(retries):
        items = read()
        it = find(items, *pats)
        if it:
            tap_item(it, what or it.text)
            time.sleep(wait)
            return True
        p.log(f"未找到文字 {pats}（第 {i + 1} 次）")
        time.sleep(1.0)
    return False
