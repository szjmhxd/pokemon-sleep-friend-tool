"""批量发送好友申请

数据来源: data/codes.json（由 fetch.sh 抓取的 fcswap 页面解析而来）

单条流程（全部走视图坐标，见 psleep.py 的坐标说明）:
    輸入研究者代碼 -> 输入 12 位数字 -> 確定 -> 搜尋 -> 申請 -> 傳送成功 OK

设计要点
--------
1. 每条申请结束都校验是否回到「用戶資訊＆追加好友」页，回不去就先按返回，
   再不行就冷启动重进（确定性入口）。
2. 输入框是逐字符输入的：安卓的 input text 一次性发 12 位会掉字。
3. 结果全部落到 data/sent.jsonl，支持断点续跑。
"""

from __future__ import annotations

import json
import os
import random
import sys
import time

import psleep as p

HERE = os.path.dirname(os.path.abspath(__file__))
CODES = os.path.join(HERE, "data", "codes.json")
LOG = os.path.join(HERE, "data", "sent.jsonl")

# --- 坐标（视图 500x1088），全部实测过
XY = {
    "btn_enter_code": (250, 782),   # 追加好友 -> 輸入研究者代碼
    "field": (250, 536),            # 彈窗輸入框
    "btn_confirm": (431, 622),      # 键盘弹起时的「確定」
    "btn_search": (357, 655),       # 「搜尋」
    "btn_apply": (401, 533),        # 搜尋結果的「申請」
    "btn_close": (250, 662),        # 搜尋結果的「關閉」
    "btn_ok": (247, 614),           # 通用 OK
}


def load_history() -> dict[str, list[str]]:
    """code -> 依次出现过的状态列表。

    started 是「即将点申請」的预写记录，sent 是确认成功。
    """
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


def type_code(code: str) -> None:
    """逐字符输入。input text 连发会掉字符，中间加 220ms 间隔。"""
    digits = code.replace("-", "")
    assert len(digits) == 12, code
    cmd = "; ".join(f"input text {d}; sleep 0.22" for d in digits)
    p.shell(cmd)


def on_add_page(s=None) -> bool:
    s = s or p.shot()
    return p.find("add_page", s, span=30, threshold=6) is not None


def back_to_add_page(tries: int = 4) -> bool:
    for _ in range(tries):
        if on_add_page():
            return True
        p.key(4)  # BACK
        time.sleep(1.2)
    return False


def apply_one(code: str) -> str:
    """发一条申请，返回 status: sent / not_found / error / lost"""
    if not on_add_page():
        if not back_to_add_page():
            return "lost"

    p.tap(*XY["btn_enter_code"], what="輸入研究者代碼")
    time.sleep(1.7)
    p.tap(*XY["field"], what="輸入框")
    time.sleep(1.2)
    type_code(code)
    time.sleep(0.5)
    p.tap(*XY["btn_confirm"], what="確定")
    time.sleep(1.4)

    # 確認后弹窗应回到常规态（搜尋按钮可见）。若键盘还挡着就再点一次確定
    s = p.shot()
    if p.find("btn_search_tpl", s, span=10, threshold=6) is None:
        p.tap(*XY["btn_confirm"], what="確定重试")
        time.sleep(1.4)
        s = p.shot()

    p.tap(*XY["btn_search"], what="搜尋")
    time.sleep(2.8)

    s = p.shot()
    if p.find("apply_btn", s, span=24, threshold=8):
        # 点「申請」之前先把意图落盘：万一进程在这一步被 kill，
        # 下次启动就知道这条可能已经发出去了，不会盲目重发。
        record(code, "started")
        p.tap(*XY["btn_apply"], what="申請")
        time.sleep(2.4)
        s2 = p.shot()
        if p.find("ok_btn", s2, span=40, threshold=8):
            p.tap(*XY["btn_ok"], what="OK 傳送成功")
            time.sleep(1.2)
        return "sent"

    if p.find("btn_search_tpl", s, span=10, threshold=6):
        # 搜尋没执行，弹窗还在，关掉避免卡住
        p.tap(*XY["btn_close"], what="關閉")
        time.sleep(1.2)
        return "error"

    p.tap(*XY["btn_close"], what="關閉")
    time.sleep(1.2)
    return "not_found"


MAX_ERROR_RETRY = 2


def build_todo(targets: list[str], hist: dict[str, list[str]],
               include_started: bool = False) -> tuple[list[str], dict[str, str]]:
    """按历史记录决定这一轮要发哪些。

    sent / started 都视为已处理（started 保守跳过，避免重复申请）；
    not_found 说明代码在游戏里查不到人，重试无意义，跳过；
    error 允许再试 MAX_ERROR_RETRY 次。
    """
    todo: list[str] = []
    skipped: dict[str, str] = {}
    for c in targets:
        st = hist.get(c, [])
        if not st:
            todo.append(c)
            continue
        if "sent" in st:
            skipped[c] = "sent"
        elif "started" in st:
            if include_started:
                todo.append(c)
            else:
                skipped[c] = "started（中断，需人工确认）"
        elif st[-1] == "not_found":
            skipped[c] = "not_found（查无此人）"
        elif st.count("error") >= MAX_ERROR_RETRY:
            skipped[c] = f"error（已重试 {st.count('error')} 次）"
        else:
            todo.append(c)
    return todo, skipped


def print_status(targets: list[str], hist: dict[str, list[str]]) -> None:
    done = [c for c in targets if "sent" in hist.get(c, [])]
    started = [c for c in targets if c not in done and "started" in hist.get(c, [])]
    err = [c for c in targets if "error" in hist.get(c, []) and c not in done]
    nf = [c for c in targets if hist.get(c, []) and hist[c][-1] == "not_found"]
    rest = [c for c in targets if not hist.get(c)]
    print(f"目标总数 {len(targets)}")
    print(f"  已发送 sent      {len(done)}")
    print(f"  中断待确认 started {len(started)}   {started if started else ''}")
    print(f"  失败 error       {len(err)}   {err if err else ''}")
    print(f"  查无此人 not_found {len(nf)}   {nf if nf else ''}")
    print(f"  未处理           {len(rest)}")


def main(argv):
    limit = None
    start = 0
    include_started = "--include-started" in argv
    for i, a in enumerate(argv):
        if a == "--limit":
            limit = int(argv[i + 1])
        if a == "--start":
            start = int(argv[i + 1])

    with open(CODES, "r", encoding="utf-8") as f:
        data = json.load(f)
    targets = data["targets"]
    hist = load_history()

    if "--status" in argv:
        print_status(targets, hist)
        return

    log_path = p.init_log("run")
    p.log(f"日志: {log_path}")

    todo, skipped = build_todo(targets, hist, include_started)
    if start:
        todo = todo[start:]
    if limit:
        todo = todo[:limit]

    n_sent = sum(1 for c in targets if "sent" in hist.get(c, []))
    p.log(f"待处理 {len(todo)} 条（已发送 {n_sent}，跳过 {len(skipped)}）")
    stats: dict[str, int] = {}
    for i, code in enumerate(todo, 1):
        p.log(f"--- [{i}/{len(todo)}] {code}")
        try:
            status = apply_one(code)
        except Exception as e:  # 单条异常不影响整体
            p.log(f"异常 {code}: {e}")
            status = "error"
        stats[status] = stats.get(status, 0) + 1
        record(code, status)
        if status == "lost":
            p.log("丢失页面，冷启动重进")
            if p.force_restart():
                # 回到 新增好友 页
                navigate_to_add_page()
        time.sleep(random.uniform(0.6, 1.4))

    p.log(f"完成: {stats}")


def navigate_to_add_page() -> bool:
    """从主页走到 用戶資訊＆追加好友 页。"""
    if p.on_home():
        p.tap(*p.HOME_MENU, what="選單")
        time.sleep(2.4)
        p.tap(*p.MENU_COMMUNITY, what="社群研究")
        time.sleep(2.6)
        p.tap(*p.COMM_ADD_FRIEND, what="新增好友")
        time.sleep(2.4)
        return on_add_page()
    return False


if __name__ == "__main__":
    main(sys.argv)
