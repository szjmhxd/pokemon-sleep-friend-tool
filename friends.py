"""好友名单扫描与清理

好友名单的每一行 = 头像 + 等级 + 名字 + 「狀態」按钮 + 状态文字。
状态文字有三种：

    1天以内 / 2天以内 …        最近登录过
    7天以前                    超过 7 天没登录  -> 清理目标
    尚未领取                    刚通过申请的新好友，还没上线领礼物
                               （它不是「很久没登录」，绝不能删）

UI 里没有任何好友代码，代码只在你输入搜索时才出现，所以「排除已有好友」
只能按名字比：先在 option 1 里扫描名单存一份 data/friends.json，
option 2 搜索时读到的名字如果已经在名单里，就跳过。
"""

from __future__ import annotations

import json
import os
import re
import time

import psleep as p
import vision as v

HERE = os.path.dirname(os.path.abspath(__file__))
FRIENDS = os.path.join(HERE, "data", "friends.json")
DELETED = os.path.join(HERE, "data", "deleted.jsonl")

# 「狀態」按钮中心相对状态文字的纵向偏移（物理像素，实测 107）
BUTTON_DY = 107

# 社群研究页右上角两个图标（视图坐标）
COMM_ICON_ADD = (365, 113)   # 左：追加好友
COMM_ICON_LIST = (446, 112)  # 右：好友名單

STATUS_RX = re.compile(r"(\d+)\s*天\s*(以内|以前)|(\d+)\s*个?月\s*以前|尚未|今天|昨天|小时前")


def classify(status: str) -> tuple[str, int]:
    """返回 (类型, 天数)。类型: active / inactive / new。"""
    t = v.norm(status)
    if "尚未" in t:
        return "new", 0
    m = re.search(r"(\d+)天以前", t)
    if m:
        days = int(m.group(1))
        return ("inactive" if days >= 7 else "active"), days
    m = re.search(r"(\d+)个?月以前", t)
    if m:
        return "inactive", int(m.group(1)) * 30
    m = re.search(r"(\d+)天以内", t)
    if m:
        return "active", int(m.group(1))
    if "今天" in t or "昨天" in t or "小时前" in t:
        return "active", 0
    return "unknown", 0


class Row:
    __slots__ = ("name", "status", "level", "kind", "days", "btn_x", "btn_y")

    def __init__(self, name, status, level, btn_x, btn_y):
        self.name = name
        self.status = status
        self.level = level
        self.kind, self.days = classify(status)
        self.btn_x = btn_x
        self.btn_y = btn_y

    def __repr__(self):
        return f"<{self.name} lv{self.level} {self.status} {self.kind}>"


def parse_rows(items: list[v.Item]) -> list[Row]:
    """把一屏文字块拼成好友行。按状态文字定位行，再找同一行的名字。"""
    is_level = re.compile(r"^[^\d]{0,3}\d{1,3}$")
    statuses = [
        it
        for it in items
        if it.cx > 900 and it.score >= 0.5 and STATUS_RX.search(v.norm(it.text))
    ]
    rows: list[Row] = []
    for st in statuses:
        name = None
        level = ""
        for it in items:
            if it is st or it.cx > 900 or it.cx < 240:
                continue
            dy = it.cy - st.cy
            # 等级文字在状态文字上方约 180px，名字在其上方约 20px
            if -230 <= dy <= -120 and is_level.match(v.norm(it.text)):
                level = re.sub(r"\D", "", it.text)
                continue
            if abs(dy) > 80:
                continue
            if it.score < 0.5 or len(it.norm) < 1 or is_level.match(v.norm(it.text)):
                continue
            name = it.text
        if not name:
            continue
        # 「狀態」按钮：优先直接用 OCR 到的按钮文字定位，否则按固定偏移推
        btn = None
        for it in items:
            if it.cx > 880 and abs(it.cy - (st.cy - BUTTON_DY)) < 60:
                if re.search(r"状态", v.norm(it.text)):
                    btn = it
                    break
        # 存视图坐标，p.tap 直接可用（别存物理像素，会被二次换算）
        bx = btn.vx if btn else st.vx
        by = btn.vy if btn else st.vy - BUTTON_DY * p.VIEW_H / p.NATIVE_H
        rows.append(Row(name, st.text, level, bx, by))
    rows.sort(key=lambda r: r.btn_y)
    return rows


def scan_page(s: p.Shot | None = None) -> list[Row]:
    items = v.read(s)
    rows = parse_rows(items)
    p.log(f"本屏识别 {len(rows)} 个好友")
    return rows


def dismiss_exit_dialog(items=None) -> bool:
    """主页连按 BACK 会弹「確定要結束應用程式？」，这里顺手取消掉。"""
    items = items or v.read()
    if v.find(items, r"结束应用|结束應用|结束应用程序"):
        v.tap_text([r"^取消$"], what="取消退出游戏", retries=1)
        time.sleep(1.2)
        return True
    return False


def goto_community() -> bool:
    """回到社群研究页（好友名單 / 追加好友两个入口都从这里进）。

    以前是「不是社群研究就按返回」，页面一多就绕不出来：在追加好友页按返回
    到社群研究，再被当成未知页继续按返回，直接退回主页甚至睡眠统计。
    现在每步先认页面，再决定按返回还是走菜单。
    """
    if v.kind() == "community":
        return True

    for _ in range(5):
        items = v.read()
        k = v.kind(items)
        p.log(f"当前页面：{v.KIND_LABEL.get(k, k)}")
        if k == "community":
            return True

        if k == "dialog":
            v.dismiss_modal(items)
            continue

        if k == "home":
            p.tap(*p.HOME_MENU, what="选单")
            time.sleep(2.4)
            continue

        if k == "menu":
            # 主选单九宫格里点「社群研究」
            v.tap_text([r"^社群研究$"], what="社群研究", retries=2)
            time.sleep(1.8)
            continue

        if dismiss_exit_dialog(items):
            continue

        # 好友名单 / 追加好友 / 其他页：都只有「返回」一条路
        back = v.find(items, r"^返回$")
        if back:
            v.tap_item(back, "返回")
        else:
            p.key(4)
        time.sleep(1.8)

    p.log("导航绕不出来，冷启动重进游戏")
    if not p.force_restart():
        return False
    p.tap(*p.HOME_MENU, what="选单")
    time.sleep(2.4)
    v.tap_text([r"^社群研究$"], what="社群研究", retries=2)
    time.sleep(1.8)
    return v.kind() == "community"


def ensure_friend_list() -> bool:
    """从任意界面走到好友名单。"""
    items = v.read()
    if v.kind(items) == "friends":
        p.log("已在好友名单")
        return True

    if not goto_community():
        v.dump("community-unreachable")
        return False

    for attempt in range(3):
        # 右上角两个图标：左=追加好友，右=好友名單
        p.tap(*COMM_ICON_LIST, what="好友名單图标")
        got = v.wait_kind({"friends", "add", "community"})
        if got == "friends":
            p.log("已进入好友名单")
            return True
        p.log(f"点好友名單图标后落在「{v.KIND_LABEL.get(got, got)}」")
        if got != "community" and not goto_community():
            break

    v.dump("friend-list-unreachable")
    return False


def scan_all(max_pages: int = 12) -> list[Row]:
    """从上往下翻，收集整份名单。"""
    seen: dict[str, Row] = {}
    for page in range(1, max_pages + 1):
        rows = scan_page()
        new = 0
        for r in rows:
            if r.name not in seen:
                seen[r.name] = r
                new += 1
        p.log(f"第 {page} 屏: 新识别 {new} 个，累计 {len(seen)}")
        if new == 0 and page > 1:
            p.log("没有新好友，到底了")
            break
        x = p.Shot._px(250, p.VIEW_W, p.NATIVE_W)
        y0 = p.Shot._px(880, p.VIEW_H, p.NATIVE_H)
        y1 = p.Shot._px(420, p.VIEW_H, p.NATIVE_H)
        p.adb("shell", f"input swipe {x} {y0} {x} {y1} 300")
        time.sleep(1.8)
    return list(seen.values())


def swipe_list(down: bool = False) -> None:
    x = p.Shot._px(250, p.VIEW_W, p.NATIVE_W)
    y0 = p.Shot._px(880 if not down else 420, p.VIEW_H, p.NATIVE_H)
    y1 = p.Shot._px(420 if not down else 880, p.VIEW_H, p.NATIVE_H)
    p.adb("shell", f"input swipe {x} {y0} {x} {y1} 300")
    time.sleep(1.7)


def scroll_to_top(max_pages: int = 8) -> None:
    """往上翻到顶。比较相邻两屏的名字集合，不再变化就认为到顶。"""
    prev = ""
    for _ in range(max_pages):
        key = "|".join(r.name for r in scan_page())
        if key == prev:
            break
        prev = key
        swipe_list(down=True)


def save_snapshot(rows: list[Row]) -> None:
    data = {
        "scanned_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "friends": [
            {"name": r.name, "level": r.level, "status": r.status,
             "kind": r.kind, "days": r.days}
            for r in rows
        ],
    }
    with open(FRIENDS, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    p.log(f"名单快照写入 {FRIENDS}（{len(rows)} 人）")


def load_names() -> set[str]:
    if not os.path.exists(FRIENDS):
        return set()
    with open(FRIENDS, "r", encoding="utf-8") as f:
        return {v.norm(x["name"]) for x in json.load(f)["friends"]}


def find_on_screen(name: str) -> Row | None:
    return next((r for r in scan_page() if v.norm(r.name) == v.norm(name)), None)


def bring_into_view(name: str, max_pages: int = 10) -> Row | None:
    """回到列表顶部再往下翻，直到目标出现在当前屏。坐标必须现扫现用。"""
    scroll_to_top()
    for page in range(max_pages):
        row = find_on_screen(name)
        if row:
            p.log(f"{name} 在第 {page + 1} 屏")
            return row
        swipe_list(down=False)
    return None


def name_in(text: str, name: str) -> bool:
    """OCR 常把名字读错一两个字，用相邻两字的片段做宽松匹配。"""
    n = v.norm(name)
    if not n:
        return False
    pairs = [n[i:i + 2] for i in range(len(n) - 1)] or [n]
    return any(p in text for p in pairs)


def delete_one(name: str) -> str:
    """删掉指定名字的好友。返回 done / not_found / stuck。"""
    target = find_on_screen(name) or bring_into_view(name)
    if not target:
        p.log(f"整份名单都找不到 {name}")
        return "not_found"

    p.log(f"打开 {target.name} 的详情（{target.status}）")
    p.tap(target.btn_x, target.btn_y, what=f"{target.name} 狀態")
    time.sleep(2.2)

    # 详情卡的「好友設定 / 好友删除」在卡片下方，看不到就往上拖。
    # 起点必须落在卡片内容区（y≈700），落在 OK 按钮上拖不动。
    found = False
    for attempt in range(3):
        btn = v.find(v.read(), r"好友删除|从好友删除|从好友移除|删除好友")
        if btn:
            v.tap_item(btn, "好友删除")
            found = True
            break
        p.log(f"没看到删除按钮，滚动详情卡（第 {attempt + 1} 次）")
        x = p.Shot._px(250, p.VIEW_W, p.NATIVE_W)
        y0 = p.Shot._px(700, p.VIEW_H, p.NATIVE_H)
        y1 = p.Shot._px(300, p.VIEW_H, p.NATIVE_H)
        p.adb("shell", f"input swipe {x} {y0} {x} {y1} 500")
        time.sleep(1.6)
    if not found:
        p.log("找不到删除按钮，放弃这条")
        p.key(4)
        return "stuck"

    time.sleep(2.0)
    items = v.read()
    dialog = "".join(it.norm for it in items)
    # 确认弹窗会写明「要将 XXX 从好友中删除」，对不上就不敢点 OK
    if not name_in(dialog, name):
        p.log(f"确认弹窗里没出现「{name}」，取消这次删除")
        v.tap_text([r"^取消$"], what="取消删除", retries=1)
        p.key(4)
        return "mismatch"

    ok = v.find(items, r"^ok$|^确定$|^确认$")
    if ok:
        v.tap_item(ok, "确认删除")
        time.sleep(2.6)
    ok2 = v.find(v.read(), r"^ok$|^确定$")
    if ok2:
        v.tap_item(ok2, "关闭已删除提示")
        time.sleep(1.6)

    with open(DELETED, "a", encoding="utf-8") as f:
        f.write(json.dumps({"name": name, "status": target.status,
                            "ts": time.strftime("%Y-%m-%d %H:%M:%S")},
                           ensure_ascii=False) + "\n")
    p.log(f"已删除 {name}（{target.status}）")
    return "done"


# ---------------------------------------------------------------- CLI


def summarize(rows: list[Row]) -> None:
    inactive = [r for r in rows if r.kind == "inactive"]
    new = [r for r in rows if r.kind == "new"]
    active = [r for r in rows if r.kind == "active"]
    unknown = [r for r in rows if r.kind == "unknown"]
    print(f"\n共扫描 {len(rows)} 个好友：活跃 {len(active)}、"
          f"7 天以上未登录 {len(inactive)}、尚未领取 {len(new)}、未识别状态 {len(unknown)}")
    if inactive:
        print("\n7 天以上未登录：")
        for i, r in enumerate(inactive, 1):
            print(f"  {i:2d}. {r.name}  lv{r.level or '?'}  {r.status}")
    if new:
        print("\n尚未领取（新好友，不删）：")
        for r in new:
            print(f"      {r.name}  lv{r.level or '?'}")
    if unknown:
        print("\n状态没读出来（会被跳过）：")
        for r in unknown:
            print(f"      {r.name}  {r.status!r}")


if __name__ == "__main__":
    import sys

    import env

    if env.ensure() is None:
        raise SystemExit("adb 或设备没准备好")
    p.init_log("friends")
    cmd = sys.argv[1] if len(sys.argv) > 1 else "scan"
    if not ensure_friend_list():
        raise SystemExit("进不到好友名单")
    rows = scan_all()
    save_snapshot(rows)
    summarize(rows)

