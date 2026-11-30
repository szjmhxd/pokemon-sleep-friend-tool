"""Pokémon Sleep 好友工具（交互式命令行）

    1  清理 7 天以上未登录的好友
    2  批量发送好友申请
    3  记录管理（清掉记录以重新申请）
    0  退出

每一步都在屏幕上实时打印，同时写 data/logs/latest.log。
"""

from __future__ import annotations

import json
import os
import sys
import time

import add_friends as af
import env
import paths as _paths
import friends as fr
import psleep as p
import vision as v

HERE = _paths.BASE
SENT = af.LOG


def hr(ch: str = "─", n: int = 60) -> None:
    print(ch * n, flush=True)


_eof = False


def ask(prompt: str, default: str = "") -> str:
    """读一行输入。管道/重定向到结尾时记 _eof，主循环据此退出。"""
    global _eof
    try:
        s = input(prompt).strip()
    except (EOFError, KeyboardInterrupt):
        print()
        _eof = True
        return default
    return s or default


def ensure_game() -> bool:
    """确保设备上装了游戏、游戏在前台，并且能截到图。"""
    print("检查设备…", flush=True)
    try:
        out = p.shell("echo ok")
    except Exception as e:
        print(f"adb 不可用: {e}")
        print("重新跑一次环境自检：python env.py")
        return False
    if "ok" not in out:
        print("adb 无响应，重新插拔或 adb connect 之后跑 python env.py")
        return False
    print(f"设备     {p.serial()}", flush=True)
    p.calibrate()

    if not p.installed():
        print(f"这台设备上没有装 Pokémon Sleep（{p.PKG}）。")
        print("换一台装好游戏的设备：菜单里选 4 重新选设备。")
        return False

    if not p.ensure_front():
        print("游戏不在前台，正在冷启动（约 40 秒）…", flush=True)
        if not p.force_restart():
            print("启动失败：" + v.dump("boot-fail"))
            return False
    print("设备就绪", flush=True)
    return True


def boot() -> bool:
    """启动前的环境自检：adb 有没有、用哪台设备、那台设备装没装游戏。"""
    print()
    hr("=")
    print("  环境自检")
    hr("=")
    if not env.ensure():
        print("\nadb 或设备没准备好。按上面的提示弄好后重新运行本程序。")
        return False
    try:
        p.calibrate()
    except Exception as e:
        print(f"读设备分辨率失败（不影响使用）：{e}")
    return True


# ---------------------------------------------------------------- 选项 1


def opt_clean() -> None:
    p.init_log("clean")
    print("\n[清理 7 天以上未登录的好友]\n", flush=True)
    if not ensure_game():
        return

    print("进入好友名单…", flush=True)
    if not fr.ensure_friend_list():
        print("进不到好友名单。当前画面和识别结果已存到 data/logs/fail/")
        return

    print("开始扫描（每屏约 3 秒 OCR）…", flush=True)
    rows = fr.scan_all()
    if not rows:
        print("一个好友都没读到，可能 OCR 或界面有问题")
        return
    fr.save_snapshot(rows)

    active = [r for r in rows if r.kind == "active"]
    inactive = [r for r in rows if r.kind == "inactive"]
    new = [r for r in rows if r.kind == "new"]
    unknown = [r for r in rows if r.kind == "unknown"]

    hr()
    print(f"扫描完成：共 {len(rows)} 个好友")
    print(f"  活跃            {len(active)}")
    print(f"  7 天以上未登录  {len(inactive)}")
    print(f"  尚未领取(新好友) {len(new)}   <- 不会删")
    if unknown:
        print(f"  状态未识别       {len(unknown)}   <- 不会删")
    hr()

    if new:
        print("新好友（尚未领取礼物，不是长期未登录）：")
        for r in new:
            print(f"    {r.name}  lv{r.level or '?'}")
        hr()

    if not inactive:
        print("没有 7 天以上未登录的好友，无需清理。")
        return

    print("7 天以上未登录：")
    for i, r in enumerate(inactive, 1):
        print(f"  {i:2d}. {r.name:20s} lv{r.level or '?':>3s}   {r.status}")
    hr()

    detail = [r for r in inactive if r.days > 7]
    if detail:
        print(f"其中超过 7 天的有 {len(detail)} 个：")
        for r in detail:
            print(f"    {r.name}  {r.status}")
        hr()

    ans = ask("输入要删除的编号（空格分隔，如 1 3 5），all 全删，回车跳过: ")
    if ans.lower() in ("", "n", "no", "none"):
        print("已跳过，未删除任何人。")
        return
    if ans.lower() == "all":
        chosen = inactive
    else:
        chosen = []
        for tok in ans.replace(",", " ").split():
            if tok.isdigit() and 1 <= int(tok) <= len(inactive):
                chosen.append(inactive[int(tok) - 1])
    if not chosen:
        print("编号无效，未删除。")
        return

    print(f"\n即将删除 {len(chosen)} 个：" + "、".join(r.name for r in chosen))
    if ask("确认？(y/N): ").lower() not in ("y", "yes"):
        print("已取消。")
        return

    done, failed = [], []
    for i, r in enumerate(chosen, 1):
        print(f"\n[{i}/{len(chosen)}] 删除 {r.name}（{r.status}）…", flush=True)
        try:
            st = fr.delete_one(r.name)
        except Exception as e:
            p.log(f"删除异常 {r.name}: {e}")
            st = "stuck"
        if st == "done":
            print("    -> 已删除", flush=True)
            done.append(r.name)
        else:
            print(f"    -> 失败（{st}）", flush=True)
            failed.append(r.name)

    hr()
    print(f"删除完成：成功 {len(done)}，失败 {len(failed)}")
    if failed:
        print("失败：" + "、".join(failed))
    print("记录见 data/deleted.jsonl")


# ---------------------------------------------------------------- 选项 2


def opt_apply(limit: int | None = None) -> None:
    p.init_log("apply")
    print("\n[批量发送好友申请]\n", flush=True)
    if not ensure_game():
        return
    if not af.ensure_add_page():
        print("进不到「用戶資訊＆追加好友」页。当前画面已存到 data/logs/fail/")
        return
    af.run(limit=limit)


# ---------------------------------------------------------------- 选项 3


def load_lines() -> list[dict]:
    rows = []
    if os.path.exists(SENT):
        with open(SENT, "r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if line:
                    try:
                        rows.append(json.loads(line))
                    except Exception:
                        pass
    return rows


def rewrite(rows: list[dict]) -> None:
    bak = SENT + ".bak"
    if os.path.exists(SENT):
        os.replace(SENT, bak)
    with open(SENT, "w", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
    print(f"已写入 {len(rows)} 行，原文件备份为 {os.path.basename(bak)}")


def opt_records() -> None:
    rows = load_lines()
    if not rows:
        print("还没有任何申请记录。")
        return
    by_code: dict[str, list[str]] = {}
    for r in rows:
        by_code.setdefault(r.get("code", "?"), []).append(r.get("status", "?"))
    sent = [c for c, st in by_code.items() if "sent" in st]
    nf = [c for c, st in by_code.items() if st[-1] == "not_found"]
    started = [c for c, st in by_code.items() if "started" in st and "sent" not in st]

    hr()
    print(f"记录文件 {SENT}")
    print(f"  代码总数   {len(by_code)}")
    print(f"  已发送     {len(sent)}")
    print(f"  查无此人   {len(nf)}")
    print(f"  中断未确认 {len(started)}  {started if started else ''}")
    hr()
    print("1) 清空全部记录（所有代码重新可申请）")
    print("2) 只清「已发送」（想给拒收/未同意的人再发一次）")
    print("3) 清除指定代码")
    print("4) 清除「查无此人」")
    print("0) 返回")
    c = ask("选择: ")
    if c == "1":
        if ask(f"确认清空 {len(by_code)} 条记录？(y/N): ").lower() == "y":
            rewrite([])
    elif c == "2":
        if ask(f"确认清除 {len(sent)} 条已发送记录？(y/N): ").lower() == "y":
            rewrite([r for r in rows if r.get("code") not in sent])
    elif c == "3":
        code = ask("输入要清除的代码（如 1234-5678-9012）: ")
        code = code.replace(" ", "")
        if code:
            rest = [r for r in rows if r.get("code") != code]
            if len(rest) == len(rows):
                print("没有这个代码的记录")
            else:
                rewrite(rest)
    elif c == "4":
        if nf:
            rewrite([r for r in rows if r.get("code") not in nf])
        else:
            print("没有查无此人的记录")
    else:
        return
    print("完成。下次跑 2 会按新记录判断。")


# ---------------------------------------------------------------- 主循环


def main() -> None:
    try:
        _main()
    except KeyboardInterrupt:
        # Ctrl+C 不该甩一屏 traceback：adb 调用会在这里抛出，
        # 打断点可能正好落在 subprocess 里，只提示一句就退出。
        print("\n\n已中断。已写入的记录不会丢（data/sent.jsonl）。")
    except Exception:
        import traceback

        traceback.print_exc()
        print("\n出错了。完整日志：data/logs/latest.log")


def selftest() -> int:
    """自检：不碰设备，只验证 OCR 引擎在打包后的 exe 里能不能跑起来。"""
    import numpy as np
    from PIL import Image

    sample = _paths.resource("assets", "selftest.png")
    print(f"样本      {sample}")
    if not os.path.exists(sample):
        print("找不到自检图，exe 可能没打包完全")
        return 2
    img = Image.open(sample).convert("RGB")
    out, _ = v.engine()(np.asarray(img))
    texts = [t for _b, t, _s in (out or [])]
    print(f"OCR       认出 {len(texts)} 块文字")
    for t in texts[:8]:
        print(f"          {t}")
    if len(texts) < 5:
        print("\n自检失败：OCR 模型没加载起来")
        return 1
    print("\n自检通过：OCR 可用")
    return 0


def _main() -> None:
    if len(sys.argv) > 1 and sys.argv[1] in ("--selftest", "-t"):
        sys.exit(selftest())

    interactive = len(sys.argv) == 1

    if not interactive:
        cmd = sys.argv[1]
        extra = sys.argv[2] if len(sys.argv) > 2 else None
        if env.ensure(interactive=False) is None:
            return
        if cmd == "1":
            opt_clean()
            return
        if cmd == "2":
            opt_apply(int(extra) if extra and extra.isdigit() else None)
            return
        if cmd == "3":
            opt_records()
            return
        if cmd == "0":
            return

    if not boot():
        return

    while True:
        print()
        hr("=")
        print("  Pokémon Sleep 好友工具")
        model = env.load_config().get("model") or ""
        print(f"  设备 {p.serial()}  {model}")
        print(f"  adb  {env.ADB}")
        hr("=")
        print("  1  清理 7 天以上未登录的好友")
        print("  2  批量发送好友申请")
        print("  3  记录管理（清记录以重新申请）")
        print("  4  换设备（重新选择）")
        print("  0  退出")
        hr()
        c = ask("请选择: ")
        if _eof:
            print("输入结束，退出")
            return
        if c == "1":
            opt_clean()
        elif c == "2":
            opt_apply()
        elif c == "3":
            opt_records()
        elif c == "4":
            if env.ensure():
                print(f"已切换到 {p.serial()}")
        elif c in ("0", "q", "exit"):
            print("再见")
            return
        else:
            print("无效选项")


if __name__ == "__main__":
    main()
