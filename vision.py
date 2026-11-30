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
        "刪": "删",
        "從": "从",
        "關": "关",
        "閉": "闭",
        "確": "确",
        "認": "认",
        "：": ":",
        # 游戏字体偏繁体，OCR 输出繁简不定，逐字匹配必须先把两边都归一。
        # 下面这些是实际踩到过的：同一句「輸入研究者代碼」，一次读成简体、
        # 一次读成「輸入研究者代碼」，正则只写一种就永远漏。
        "輸": "输",
        "讀": "读",
        "選": "选",
        "開": "开",
        "尋": "寻",
        "戶": "户",
        "資": "资",
        "設": "设",
        "點": "点",
        "擊": "击",
        "個": "个",
        "這": "这",
        "於": "于",
        "時": "时",
        "間": "间",
        "們": "们",
        "與": "与",
        "隊": "队",
        "復": "复",
        "製": "制",
        "請": "请",
        # OCR 字形误认（同一处的字被读错，靠字面匹配救回来）
        "翰": "输",
        "傅": "传",
        "懿": "认",
        "碓": "确",
        "餐": "资",
        "尸": "户",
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


def read_text(s: p.Shot, vx0, vy0, vx1, vy1) -> str:
    """只 OCR 一小块区域，返回拼起来的一行字。

    整屏 OCR 会把背景里的东西也读进来——「您的研究者代碼 1280-7564-4597」
    就在输入弹窗后面，按「屏上任何 12 位数字」去找输入内容会永远读到自己的
    代码。所以读输入框必须限定在输入框那一块像素里。
    """
    import numpy as np

    crop = s.crop_rgb(vx0, vy0, vx1, vy1)
    out, _ = engine()(np.asarray(crop.convert("RGB")))
    return "".join(t for _b, t, _sc in (out or [])).strip()


def find(items: list[Item], *pats: str, min_score: float = 0.45) -> Item | None:
    """按顺序找第一个命中。pats 里可以用正则或普通字面量。

    统一 IGNORECASE：OCR 出来的是「OK」，写成 ^ok$ 会匹配不上。
    """
    for pat in pats:
        rx = re.compile(pat, re.I)
        for it in items:
            if it.score < min_score:
                continue
            if rx.search(it.norm) or rx.search(it.text):
                return it
    return None


def find_all(items: list[Item], *pats: str, min_score: float = 0.45) -> list[Item]:
    rx = re.compile("|".join(pats), re.I)
    return [it for it in items if it.score >= min_score and rx.search(it.norm)]


def _pairs(s: str) -> set[str]:
    return {s[i : i + 2] for i in range(len(s) - 1)} or {s}


def find_fuzzy(items: list[Item], target: str, min_ratio: float = 0.5,
               min_score: float = 0.45) -> Item | None:
    """按相邻两字的重合度找文字，容忍 OCR 认错一两个字。

    这是给「按标签点名某个按钮」用的：正则要求一字不差，而 OCR 会把
    「輸入研究者代碼」读成「翰入研究者代」、「搜尋」读成「搜用尸」。
    """
    want = _pairs(norm(target))
    best, best_r = None, 0.0
    for it in items:
        if it.score < min_score:
            continue
        got = _pairs(it.norm)
        r = len(want & got) / len(want)
        if r > best_r:
            best, best_r = it, r
    return best if best_r >= min_ratio else None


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


# ---------------------------------------------------------------- 页面识别
#
# 这个游戏的每个页面都有一个固定标题，而且几处标志性文字不会同时出现在
# 两个页面上。按标题认页面，比「点固定坐标然后祈祷」可靠得多。

KIND_LABEL = {
    "home": "主页",
    "menu": "主选单",
    "community": "社群研究",
    "friends": "好友名单",
    "add": "追加好友",
    "add_dialog": "输入代码弹窗",
    "dialog": "弹窗",
    "other": "未知页面",
}


def kind(items: list[Item] | None = None) -> str:
    """认当前页面：home / community / friends / add / add_dialog / other"""
    items = items or read()
    # 弹窗（传送结果、输入错误、确认框）会盖住整页，先认它
    if find(items, r"^ok$|^OK$") and find(items, r"成功|错误|申請|申请|取消|确认|確認"):
        return "dialog"
    # 输入弹窗叠在追加好友页上，页面标题还在，所以必须排在 add 前面。
    # 认它靠「研究者代碼」标签 + 取消按钮：标签 OCR 时常掉最后一个字
    # （「研究者代」），逐字正则会漏，这里用两字重合度兜住。
    if find(items, r"^取消$") and (
        find_fuzzy(items, "研究者代碼", min_ratio=0.5)
        or find(items, r"輸入?代[码碼]|请输入代")
    ):
        return "add_dialog"
    if find(items, r"等待同意") and find(items, r"好友名"):
        return "friends"
    if find(items, r"输入研究者代码") or (
        find(items, r"追加好友") and find(items, r"研究者代码")
    ):
        return "add"
    # 主选单必须排在社群研究前面：主选单的格子里也有一项叫「社群研究」，
    # 之前就是它让导航以为已经在社群研究页，然后去点主选单右上角的礼物盒。
    if find(items, r"^主选单$|^主选軍$|^各種选单$|^各种选单$|平均睡眠"):
        return "menu"
    title = find(items, r"^社群研究$")
    if title and title.vy < 220:
        return "community"
    if find(items, r"最近收到|研究更新|分享设定"):
        return "community"
    if find(items, r"^选单$|^睡觉$|^宝可梦$|总能量|^研究级"):
        return "home"
    return "other"


def describe(items: list[Item] | None = None) -> str:
    items = items or read()
    return "／".join(it.text for it in items[:8]) or "（没有文字）"


def wait_kind(want, timeout: float = 9.0) -> str:
    """等到页面变成想要的那种为止，返回最后一次认出来的页面。

    游戏切页有 1-3 秒的空白/加载态，这一层专门用来消化它：
    点了图标之后不要立刻判断「没进去」，多等几帧。
    """
    import time

    want = {want} if isinstance(want, str) else set(want)
    t0 = time.time()
    last = "other"
    while time.time() - t0 < timeout:
        last = kind()
        if last in want:
            return last
        time.sleep(0.4)
    return last


def dismiss_modal(items: list[Item] | None = None) -> bool:
    """有弹窗就点掉它（优先 OK，其次取消）。返回是否点了。"""
    import time

    items = items or read()
    if kind(items) != "dialog":
        return False
    it = find(items, r"^ok$|^OK$|^确定$|^确认$|^取消$")
    if it:
        tap_item(it, "关掉弹窗")
        time.sleep(1.1)
        return True
    return False


def dump(tag: str, items: list[Item] | None = None) -> str:
    """把当前画面和识别结果存进 data/logs/fail/，返回 png 路径。

    出问题的时候截图比日志有用：能直接看出卡在哪个弹窗、按钮跑哪去了。
    """
    import os
    import time as _t

    d = os.path.join(p.LOG_DIR, "fail")
    os.makedirs(d, exist_ok=True)
    stamp = _t.strftime("%Y%m%d-%H%M%S")
    base = os.path.join(d, f"{stamp}-{tag}")
    s = p.shot()
    s.img.save(base + ".png")
    rows = items if items is not None else read(s)
    with open(base + ".txt", "w", encoding="utf-8") as f:
        f.write(f"{_t.strftime('%Y-%m-%d %H:%M:%S')}  页面={kind(rows)}\n")
        for it in rows:
            f.write(f"view=({it.vx:6.1f},{it.vy:6.1f}) score={it.score:.2f} {it.text}\n")
    p.log(f"现场已存 {base}.png / .txt")
    return base + ".png"
