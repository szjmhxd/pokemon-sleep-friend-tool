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
import shutil
import sys
import time

import paths as _paths
import friends as fr
import psleep as p
import vision as v

HERE = _paths.BASE
CODES = os.path.join(_paths.DATA_DIR, "codes.json")
LOG = os.path.join(_paths.DATA_DIR, "sent.jsonl")

MAX_ERROR_RETRY = 2

# 实测布局（视图坐标 500x1088）
#
# 「用餐&追加好友」页本身只有两个按钮：讀取二維條碼 y≈699、
# 輸入研究者代碼 y≈779。点后者弹出「搜尋用戶」对话框，输入框在 y≈534，
# 取消 y≈656 / 搜尋 y≈656。键盘弹起后这两颗按钮被键盘盖住，必须先按
# 输入法的「確定」把键盘收掉。
XY = {
    "entry": (250, 779),     # 追加好友页「輸入研究者代碼」按钮
    "field": (242, 534),     # 弹窗输入框
    "ime_done": (434, 624),  # 输入法自带的「確定」（收键盘，不提交）
    "search": (357, 656),    # 弹窗「搜尋」
    "cancel": (143, 656),    # 弹窗「取消」
    "apply": (401, 533),     # 搜尋結果卡片的「申請」
    "close": (250, 662),     # 搜尋结果页「關閉」/ 无结果时的关闭
    "ok": (250, 610),        # 回执弹窗的 OK
}

# 输入框文字所在区域（视图坐标）。只 OCR 这一小块，避免把背后自己的
# 「您的研究者代碼 1280-7564-4597」读成输入内容。
FIELD_BOX = (40, 500, 460, 575)

# 数字键 KEYCODE_0..9 = 7..16
KEYCODE = {str(d): 7 + d for d in range(10)}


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
    # 输入弹窗叠在追加好友页上，也算在这一页
    return v.kind(items) in ("add", "add_dialog")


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
    if k == "add_dialog":
        # 上一条中断留下的弹窗，按返回收掉（返回只关弹窗，不会退页面）
        p.key(4)
        time.sleep(1.2)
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


# ---------------------------------------------------------------- 输入弹窗


def open_dialog(retries: int = 3) -> bool:
    """点「輸入研究者代碼」把「搜尋用戶」弹窗打开。

    这一步以前靠点文字「输入研究者代码」，OCR 把繁简读花就直接点空，
    弹窗根本没开，后面所有输入都落在页面空白处。现在按固定坐标点按钮，
    再用弹窗自己的特征（研究者代碼标签＋取消按钮）确认真的开了。
    """
    items = v.read()
    if keyboard_up(items):
        # 上一条留下的键盘，先收掉，否则后面点的坐标全落在键盘上
        hide_keyboard()
        items = v.read()
    if v.kind(items) == "add_dialog":
        return True
    for attempt in range(retries):
        p.tap(*XY["entry"], what="輸入研究者代碼按钮")
        time.sleep(1.6)
        if v.wait_kind({"add_dialog"}, timeout=4.0) == "add_dialog":
            p.log("输入弹窗已打开")
            return True
        p.log(f"点完没看到输入弹窗（第 {attempt + 1} 次）")
        # 落点不确定：可能是没开，也可能是弹在别处又关了。返回一次收干净。
        p.key(4)
        time.sleep(1.2)
    v.dump("add-dialog-unopen")
    return False


def close_dialog() -> None:
    """关掉输入弹窗并回到追加好友页。键盘弹起时「取消」被盖住，用返回键。"""
    for _ in range(2):
        if v.kind() != "add_dialog":
            return
        p.key(4)
        time.sleep(1.2)
    if v.kind() == "add_dialog":
        p.tap(*XY["cancel"], what="取消")
        time.sleep(1.2)


def field_text(s: p.Shot | None = None) -> str:
    """只读输入框那一块，返回纯数字（去掉游戏自动加的横线）。"""
    s = s or p.shot()
    return re.sub(r"\D", "", v.read_text(s, *FIELD_BOX))


def type_code(code: str, retries: int = 3) -> bool:
    """在弹窗里输入 12 位代码并回读校验。

    两个坑：
    1. `input text 123456789012` 会被输入法吞字符（实测 12 位只进 8~10 位），
       必须用数字键 KEYCODE_0..9 一个一个发；
    2. 回读不能读整屏——追加好友页上写着「您的研究者代碼 1280-7564-4597」，
       按「屏上 12 位数字」去找会永远读到自己的代码，判定输入失败。
    """
    digits = re.sub(r"\D", "", code)
    for attempt in range(retries):
        if not open_dialog():
            return False
        p.tap(*XY["field"], what="输入框")
        time.sleep(1.1)

        left = field_text()
        if left == digits:
            # 上次中断时已经输好了，直接用
            return True
        if left:
            # 不是空框，说明还留着上次的字符；返回键关掉重开一个干净的
            p.log(f"输入框里还有 {left}，关掉重开")
            close_dialog()
            continue

        for d in digits:
            p.shell(f"input keyevent {KEYCODE[d]}")
            time.sleep(0.07)
        time.sleep(0.8)

        got = field_text()
        if got == digits:
            return True
        p.log(f"输入校验不一致：读到 {got or '空'}，应为 {digits}（第 {attempt + 1} 次）")
        close_dialog()
    return False


def keyboard_up(items=None) -> bool:
    """键盘在不在。看输入法底排的空格键，比看页面特征可靠。"""
    items = items or v.read()
    return v.find(items, r"^空格$|^符號$|^符号$") is not None


def hide_keyboard() -> bool:
    """收起键盘，让弹窗的「取消 / 搜尋」重新露出来。

    返回键不能用来收键盘：这个弹窗会自己吃掉返回键，直接把对话框关掉。
    输入法自带的那颗「確定」只提交输入、不触发搜索，正合适。

    注意：键盘弹起时「取消」被盖住，此时整页特征看起来跟追加好友页一样，
    所以这里必须先用键盘特征判断，不能拿页面种类当「弹窗已关」。
    """
    for _ in range(3):
        items = v.read()
        if not keyboard_up(items):
            return v.kind(items) == "add_dialog"
        it = v.find(items, r"^确定$|^確定$")
        if it and it.vy > 560:
            v.tap_item(it, "键盘確定")
        else:
            p.tap(*XY["ime_done"], what="键盘確定（收键盘）")
        time.sleep(1.0)
    return False


def submit_search() -> bool:
    """收键盘 + 点「搜尋」。返回搜索是否真的发出去。"""
    if not hide_keyboard():
        return False
    for i in range(2):
        items = v.read()
        if v.kind(items) != "add_dialog":
            return True
        p.tap(*XY["search"], what="搜尋")
        time.sleep(2.6)
        if v.kind() != "add_dialog":
            return True
        p.log(f"搜尋 没反应（第 {i + 1} 次）")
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
        if 110 < it.vx < 330 and 530 < it.vy < 600 and it.score >= 0.45:
            if not re.fullmatch(r"[\d\s]+", t):
                name = it.text
    return name, level


def apply_one(code: str, friend_names: set[str] | None = None) -> dict:
    """发一条申请。返回 {"status": ..., "name": ...}"""
    res = {"status": "error", "name": ""}
    items = v.read()
    k = v.kind(items)
    if k not in ("add", "add_dialog"):
        if not ensure_add_page():
            res["status"] = "lost"
            return res
    elif k == "add_dialog":
        close_dialog()

    if not type_code(code):
        p.log("输入框里的代码始终对不上，放弃这条")
        close_dialog()
        res["status"] = "error"
        return res

    if not submit_search():
        v.dump(f"search-fail-{code}")
        close_dialog()
        res["status"] = "error"
        return res

    s = p.shot()
    items = v.read(s)
    name, level = read_result_card(items)
    can_apply = p.find("apply_btn", s, span=40, threshold=12) is not None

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
        can_apply = p.find("apply_btn", s, span=40, threshold=12) is not None

    res["name"] = name or ""

    if not can_apply and not name:
        # 游戏对「代码本身不存在」会弹「您輸入的研究者代碼不正確」，
        # 和「这个代码查不到人」是两回事，但都不该再试，分开记
        if v.find(items, r"不正[确確碓]|代[码碼]不|输入内容|輸入內容|代码错误"):
            okk = v.find(items, r"^ok$")
            if okk:
                v.tap_item(okk, "OK 代码不正确")
                time.sleep(1.6)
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
    time.sleep(3.0)

    s2 = p.shot()
    items2 = v.read(s2)
    ok = v.find(items2, r"^ok$")

    # 实测两种回执，文案不同：
    #   成功     「傳送成功」/「已送出好友申請」
    #   重复     「是已經傳送過好友申請的代碼」
    # 也就是说重复申请由服务端拦着，发不出去，本地的防重只是省时间。
    if v.find(items2, r"成功|已送出"):
        if ok:
            v.tap_item(ok, "OK 傳送成功")
            time.sleep(1.6)
        res["status"] = "sent"
        return res

    if v.find(items2, r"传送过|傳送過|送过好友|已.{0,3}送.{0,3}申请.*代码|的代[码碼]"):
        p.log("游戏提示：这个代码已经申请过")
        if ok:
            v.tap_item(ok, "OK 已经申请过")
            time.sleep(1.4)
        res["status"] = "duplicate"
        return res

    # 好友数 / 申请数到顶时游戏会直接拒绝，这时候继续发剩下的代码
    # 只会把一批好账号浪费成 'sent'，所以单独记一个状态让上层停下。
    if v.find(items2, r"上限|已满|已滿|無法再|无法再|数量已达"):
        p.log("游戏提示：好友或申请数量已达上限")
        if ok:
            v.tap_item(ok, "OK 数量上限")
            time.sleep(1.4)
        res["status"] = "limit"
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
    # 「中断待确认」只算那些点了申請却没有任何后续回执的：
    # 有 duplicate / already_friend 的说明流程走完了，不该再报待确认。
    settled = {"sent", "duplicate", "already_friend", "not_found", "invalid"}
    started = [
        c for c in targets
        if "started" in hist.get(c, []) and not (settled & set(hist[c]))
    ]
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
    if not os.path.exists(CODES):
        # exe 里带了一份初始清单（抓取时间的快照），第一次运行铺到 data/ 下
        seed = _paths.resource("data", "codes.json")
        if os.path.exists(seed) and os.path.abspath(seed) != os.path.abspath(CODES):
            try:
                os.makedirs(os.path.dirname(CODES), exist_ok=True)
                shutil.copy2(seed, CODES)
                print(f"已从内置清单生成 {CODES}")
            except OSError as e:
                print(f"内置清单复制失败：{e}")

    if not os.path.exists(CODES):
        print(f"\n找不到 {CODES}")
        print("它是待申请的好友代码清单。仓库里的 data/codes.json 可以直接下载来用，")
        print("也可以用自己的代码跑 fetch.sh 生成，格式：")
        print('  {"targets": ["1234-5678-9012", "1111-2222-3333"]}')
        print(f"放到这里：{CODES}")
        return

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
        elif st == "limit":
            print("    -> 好友或申请数量已达上限，停止本批", flush=True)
        elif st == "not_found":
            print("    -> 查无此人", flush=True)
        elif st == "lost":
            print("    -> 页面丢失，冷启动重进", flush=True)
        else:
            print("    -> 失败", flush=True)
        stats[st] = stats.get(st, 0) + 1
        record(code, st, {"name": res["name"]} if res["name"] else None)
        if st == "limit":
            print("\n游戏不让再加了，剩下的代码留到下次。", flush=True)
            break
        if st == "lost":
            if p.force_restart():
                ensure_add_page()
        time.sleep(random.uniform(0.6, 1.2))

    label = {"sent": "已送出", "already_friend": "已是好友",
             "duplicate": "游戏说已申请过", "not_found": "查无此人",
             "invalid": "代码不存在", "limit": "数量上限",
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
