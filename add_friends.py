"""发送好友申请

数据来源: data/codes.json（由 fetch.sh 从 fcswap 解析）

单条链路:
    追加好友 -> 輸入研究者代碼 -> 输入 12 位 -> 確定 -> 搜尋
    -> （OCR 读结果页上的名字，已在好友名单就跳过） -> 申請 -> 傳送成功 OK

关于「已经申请过」的判断
------------------------
游戏的搜索结果页对「已申请过」和「没申请过」完全一样，都显示「申請」按钮，
没有任何状态提示，所以重复申请的防线只有两条：

1. data/sent.jsonl   本地流水，sent / started 一律跳过；
2. data/friends.json 好友名单快照，结果页读到的名字命中就跳过（对方已通过）。

第 2 条需要先跑一次菜单 1 的扫描（或 `python friends.py scan`）。
"""

from __future__ import annotations

import json
import os
import random
import re
import sys
import time

import friends as fr
import psleep as p
import vision as v

HERE = os.path.dirname(os.path.abspath(__file__))
CODES = os.path.join(HERE, "data", "codes.json")
LOG = os.path.join(HERE, "data", "sent.jsonl")

MAX_ERROR_RETRY = 2

# 弹窗内的固定坐标（视图坐标 500x1088）。这几个位置逐帧稳定。
XY = {
    "field": (242, 534),     # 彈窗輸入框
    "confirm": (435, 624),   # 键盘弹起时的「確定」
    "search": (357, 655),    # 「搜尋」（OCR 常读丢，所以写死）
    "apply": (401, 533),     # 搜尋結果的「申請」
    "close": (250, 662),     # 搜尋結果的「關閉」
}


# ---------------------------------------------------------------- 记录


def load_history() -> dict[str, list[str]]:
    hist: dict[str, list[str]] = {}
    if os.path.exists(LOG):
        with open(LOG, "r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    row = json.loads(line)
                    hist.setdefault(row["code"], []).append(row["status"])
                except Exception:
                    pass
    return hist


def record(code: str, status: str, extra: dict | None = None):
    row = {"code": code, "status": status, "ts": time.strftime("%Y-%m-%d %H:%M:%S")}
    if extra:
        row.update(extra)
    with open(LOG, "a", encoding="utf-8") as f:
        f.write(json.dumps(row, ensure_ascii=False) + "\n")
        f.flush()
        os.fsync(f.fileno())
    p.log(f"记录 {code} -> {status}")


SKIP_LABEL = {
    "sent": "已发过",
    "duplicate": "游戏说已申请过",
    "started": "已发过（上次中断）",
    "not_found": "查无此人",
    "invalid": "代码不存在",
    "already_friend": "已是好友",
    "error": "失败过",
}


def build_todo(targets, hist, include_started=False):
    todo, skipped = [], {}
    for c in targets:
        st = hist.get(c, [])
        if not st:
            todo.append(c)
            continue
        if "sent" in st:
            skipped[c] = "sent"
        elif "duplicate" in st:
            skipped[c] = "duplicate"
        elif "already_friend" in st:
            skipped[c] = "already_friend"
        elif "started" in st:
            if include_started:
                todo.append(c)
            else:
                skipped[c] = "started"
        elif st[-1] in ("not_found", "invalid"):
            skipped[c] = st[-1]
        elif st.count("error") >= MAX_ERROR_RETRY:
            skipped[c] = "error"
        else:
            todo.append(c)
    return todo, skipped


# ---------------------------------------------------------------- 页面导航


def on_add_page(items=None) -> bool:
    items = items or v.read()
    # 标题读到过「用餐&追加好友」，输入框也可能被读成「輸入研究者代碼」，
    # 所以只要出现「输入研究者代码」或「追加好友 + 研究者代码」就算到位
    return v.kind(items) == "add"


def ensure_add_page() -> bool:
    """从任意界面走到「用戶資訊＆追加好友」页。

    两次真机翻车都在这里：
    1. 点了图标后页面还在加载（只剩标题和返回），旧代码 2.4 秒就判定失败，
       于是返回社群研究、再点一次，来回循环；
    2. 点了图标其实进了好友名單，旧代码仍然当社群研究继续点同一个坐标。
    现在点完先等页面稳定，再按认出来的页面决定下一步。
    """
    items = v.read()
    k = v.kind(items)
    if k == "dialog":
        v.dismiss_modal(items)
        items = v.read()
        k = v.kind(items)
    if k == "add":
        p.log("已在追加好友页")
        return True

    if k == "friends":
        v.tap_text([r"^返回$"], what="返回社群研究", retries=1)
        time.sleep(1.8)

    if not fr.goto_community():
        v.dump("add-community-unreachable")
        return False

    for attempt in range(3):
        p.tap(*fr.COMM_ICON_ADD, what="追加好友图标")
        got = v.wait_kind({"add", "friends", "community"})
        if got == "add":
            p.log("已进入追加好友页")
            return True
        p.log(f"点追加好友图标后落在「{v.KIND_LABEL.get(got, got)}」")
        if got != "community" and not fr.goto_community():
            break

    v.dump("add-page-unreachable")
    return False


def read_input_box() -> str:
    """读出弹窗输入框里的数字（去掉分隔符）。读不到返回空串。"""
    for it in v.read():
        t = re.sub(r"\D", "", it.norm)
        if len(t) >= 8 and 380 < it.vy < 720:
            return t
    return ""


def type_code(code: str, retries: int = 3) -> bool:
    """逐字符输入并回读校验。

    input text 一次发 12 位会掉字符；即使逐字符发，偶发丢一位也会让游戏
    回「代碼不正確」，那条有效账号就被记成查无此人了（真实发生过）。
    所以输完必须回读，不一致就清空重输。
    """
    digits = re.sub(r"\D", "", code)
    for attempt in range(retries):
        p.shell("input keyevent " + " ".join(["67"] * 16))
        time.sleep(0.35)
        p.shell("; ".join(f"input text {d}; sleep 0.2" for d in digits))
        time.sleep(0.9)
        got = read_input_box()
        if got == digits:
            return True
        p.log(f"输入校验不一致：读到 {got or '空'}，应为 {digits}（第 {attempt + 1} 次）")
    return False


# ---------------------------------------------------------------- 单条申请


def read_result_card(items=None):
    """从搜索结果页读出 (名字, 等级)。没有卡片返回 (None, '')。"""
    items = items or v.read()
    level, name = "", None
    for it in items:
        t = v.norm(it.text)
        if 110 < it.vx < 330 and 480 < it.vy < 545 and re.fullmatch(r"\d{1,3}", t):
            level = t
        if 110 < it.vx < 330 and 530 < it.vy < 600 and it.score >= 0.5:
            if not re.fullmatch(r"[\d\s]+", t):
                name = it.text
    return name, level


def apply_one(code: str, friend_names: set[str] | None = None) -> dict:
    """发一条申请。返回 {"status": ..., "name": ...}"""
    res = {"status": "error", "name": ""}
    if not on_add_page():
        if not ensure_add_page():
            res["status"] = "lost"
            return res

    v.tap_text([r"^输入研究者代码$"], what="輸入研究者代碼", retries=2)
    time.sleep(1.4)
    p.tap(*XY["field"], what="输入框")
    time.sleep(1.2)
    if not type_code(code):
        p.log("输入框里的代码始终对不上，放弃这条")
        p.key(4)
        time.sleep(1.0)
        res["status"] = "error"
        return res
    p.tap(*XY["confirm"], what="確定")
    time.sleep(1.6)
    p.tap(*XY["search"], what="搜尋")
    time.sleep(3.4)

    s = p.shot()
    items = v.read(s)
    name, level = read_result_card(items)
    can_apply = p.find("apply_btn", s, span=24, threshold=8) is not None

    # 结果页偶尔加载慢，一次判定失败就记「查无此人」会把好代码永久拉黑，
    # 所以再多看几眼。
    for _ in range(2):
        if can_apply or name:
            break
        time.sleep(2.0)
        s = p.shot()
        items = v.read(s)
        n2, _ = read_result_card(items)
        name = name or n2
        can_apply = p.find("apply_btn", s, span=24, threshold=8) is not None

    res["name"] = name or ""

    if not can_apply and not name:
        # 游戏对「代码本身不存在」会弹「您輸入的研究者代碼不正確」，
        # 和「这个代码查不到人」是两回事，但都不该再试，分开记
        if v.find(items, r"不正[确確碓]|代[码碼]不|输入内容|輸入內容|代码错误"):
            okk = v.find(items, r"^ok$")
            if okk:
                v.tap_item(okk, "OK 代码不正确")
                time.sleep(1.2)
            res["status"] = "invalid"
            return res

        # 三种可能：真的查无此人 / 搜尋没点下去 / 结果页还没出来
        explicit = v.find(items, r"找不到|查无|没有找到|不存在|无此")
        still_input = v.find(items, r"^搜寻$|^搜尋$") is not None
        if explicit or not still_input:
            p.tap(*XY["close"], what="關閉")
            time.sleep(1.4)
            v.dump(f"not-found-{code}")
            res["status"] = "not_found"
            return res
        p.log("搜尋没执行，按返回重来")
        p.key(4)
        time.sleep(1.2)
        v.dump("search-not-executed")
        res["status"] = "error"
        return res

    if name and friend_names and v.norm(name) in friend_names:
        p.log(f"结果页名字 {name} 已在好友名单，跳过")
        p.tap(*XY["close"], what="關閉")
        time.sleep(1.4)
        res["status"] = "already_friend"
        return res

    record(code, "started")  # 点申請之前先落盘
    p.tap(*XY["apply"], what="申請")
    time.sleep(2.6)

    s2 = p.shot()
    items2 = v.read(s2)
    ok = v.find(items2, r"^ok$")

    # 实测两种回执，文案不同：
    #   成功     「傳送成功」/「已送出好友申請」
    #   重复     「輸入錯誤」/「這是已經傳送過好友申請的代碼」
    # 也就是说重复申请由服务端拦着，发不出去，本地的防重只是省时间。
    if v.find(items2, r"成功|已送出"):
        if ok:
            v.tap_item(ok, "OK 傳送成功")
            time.sleep(1.4)
        res["status"] = "sent"
        return res

    if v.find(items2, r"传送过|傳送過|送过好友|已.{0,3}送.{0,3}申请.*代码|的代[码碼]"):
        p.log("游戏提示：这个代码已经申请过")
        if ok:
            v.tap_item(ok, "OK 已经申请过")
            time.sleep(1.2)
        res["status"] = "duplicate"
        return res

    # 两种回执都没读到：申请已经点下去了，保守按已发送记录，另存现场
    p.log("没读到传送结果提示，仍然按已发送记录（记录里有 started 可核对）")
    if ok:
        v.tap_item(ok, "OK")
        time.sleep(1.2)
    v.dump("apply-no-receipt")
    res["status"] = "sent"
    return res


# ---------------------------------------------------------------- 流程


def print_status(targets, hist):
    done = sum(1 for c in targets if "sent" in hist.get(c, []))
    started = [c for c in targets if c not in [] and "started" in hist.get(c, [])]
    started = [c for c in started if "sent" not in hist[c]]
    nf = [c for c in targets if hist.get(c) and hist[c][-1] == "not_found"]
    inv = [c for c in targets if hist.get(c) and hist[c][-1] == "invalid"]
    dup = [c for c in targets if "duplicate" in hist.get(c, []) and "sent" not in hist.get(c, [])]
    rest = [c for c in targets if not hist.get(c)]
    print(f"目标总数 {len(targets)}")
    print(f"  已发送 sent        {done}")
    print(f"  游戏说已申请过     {len(dup)}")
    print(f"  中断待确认 started  {len(started)}  {started if started else ''}")
    print(f"  查无此人 not_found  {len(nf)}")
    print(f"  代码不存在 invalid  {len(inv)}")
    print(f"  未处理              {len(rest)}")


def run(limit: int | None = None, include_started: bool = False) -> None:
    with open(CODES, "r", encoding="utf-8") as f:
        data = json.load(f)
    targets = data["targets"]
    hist = load_history()
    todo, skipped = build_todo(targets, hist, include_started)

    print()
    print("=" * 60)
    print(f"代码来源  {data.get('source', 'https://www.fcswap.com/game/pokemon-sleep/')}")
    print(f"抓取时间  {data.get('fetched_at', '-')}")
    print(f"解析到    {len(targets)} 条（已排除自己的代码）")
    print(f"本地已发  {sum(1 for c in targets if 'sent' in hist.get(c, []))} 条")
    if skipped:
        reasons: dict[str, int] = {}
        for why in skipped.values():
            reasons[why] = reasons.get(why, 0) + 1
        detail = "、".join(f"{SKIP_LABEL.get(k, k)} {n}" for k, n in reasons.items())
        print(f"跳过      {len(skipped)} 条（{detail}）")
    print(f"待申请    {len(todo)} 条")
    print("=" * 60)
    p.log(f"待申请 {len(todo)} 条，跳过 {len(skipped)} 条")

    if not todo:
        print("\n没有待申请的代码。想重发就去菜单 3 清掉对应记录。")
        return
    if limit:
        todo = todo[:limit]

    names = fr.load_names()
    if names:
        p.log(f"好友名单 {len(names)} 个名字，用于跳过已通过申请的搜索结果")
    else:
        p.log("没有好友名单快照，无法按名字排除已是好友的人（跑一次菜单 1 生成）")

    stats: dict[str, int] = {}
    for i, code in enumerate(todo, 1):
        print(f"\n[{i}/{len(todo)}] 申请 {code}  ...", flush=True)
        try:
            res = apply_one(code, names)
        except Exception as e:
            p.log(f"异常 {code}: {e}")
            res = {"status": "error", "name": ""}
        st = res["status"]
        if st == "sent":
            print(f"    -> 已送出 {res['name']}", flush=True)
        elif st == "already_friend":
            print(f"    -> 已是好友，跳过 {res['name']}", flush=True)
        elif st == "duplicate":
            print("    -> 这个代码之前申请过，游戏拒绝重发", flush=True)
        elif st == "invalid":
            print("    -> 代码不存在（游戏提示輸入不正確）", flush=True)
        elif st == "not_found":
            print("    -> 查无此人", flush=True)
        elif st == "lost":
            print("    -> 页面丢失，冷启动重进", flush=True)
        else:
            print("    -> 失败", flush=True)
        stats[st] = stats.get(st, 0) + 1
        record(code, st, {"name": res["name"]} if res["name"] else None)
        if st == "lost":
            if p.force_restart():
                ensure_add_page()
        time.sleep(random.uniform(0.6, 1.2))

    label = {"sent": "已送出", "already_friend": "已是好友",
             "duplicate": "游戏说已申请过", "not_found": "查无此人",
             "invalid": "代码不存在",
             "error": "失败", "lost": "页面丢失"}
    print("\n" + "=" * 60)
    for k, n in stats.items():
        print(f"  {label.get(k, k):8s} {n} 条")
    print("=" * 60)


def main(argv):
    limit = None
    for i, a in enumerate(argv):
        if a == "--limit":
            limit = int(argv[i + 1])
    if "--status" in argv:
        with open(CODES, "r", encoding="utf-8") as f:
            targets = json.load(f)["targets"]
        print_status(targets, load_history())
        return
    import env

    if env.ensure() is None:
        return
    p.init_log("apply")
    run(limit=limit, include_started="--include-started" in argv)


if __name__ == "__main__":
    main(sys.argv)
