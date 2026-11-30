"""Pokémon Sleep 自动化核心库

坐标体系
--------
游戏在 1220x2656 的物理分辨率下渲染。为了写起来直观，所有对外坐标都用
"视图坐标" (500x1088)，内部再换算成物理坐标。

为什么不直接写物理坐标：换设备/换分辨率时只需要改 NATIVE_W/H 和 VIEW_W/H，
逻辑代码不用动。
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import time

import numpy as np
from PIL import Image

import env

# ---------------------------------------------------------------- 基础配置

PKG = "jp.pokemon.pokemonsleep"
ACTIVITY = "jp.pokemon.pokemonsleep/.commonutility.UnityPlayerActivity"

VIEW_W, VIEW_H = 500, 1088
NATIVE_W, NATIVE_H = 1220, 2656

import paths as _paths

TPL_DIR = _paths.TPL_DIR
SHOT_DIR = _paths.SHOT_DIR
LOG_DIR = os.path.join(_paths.DATA_DIR, "logs")
os.makedirs(TPL_DIR, exist_ok=True)
os.makedirs(SHOT_DIR, exist_ok=True)
os.makedirs(LOG_DIR, exist_ok=True)

# ---------------------------------------------------------------- 分辨率校准
#
# 所有坐标都按「视图坐标 500x1088」写，内部乘 NATIVE/VIEW 换成物理像素。
# NATIVE 默认取当初标定用的 1220x2656，启动时按设备实际分辨率改一次，
# 这样换一台不同分辨率的手机，坐标仍然落在同一个相对位置。

_calibrated = False


def calibrate(force: bool = False) -> tuple[int, int]:
    global NATIVE_W, NATIVE_H, _calibrated
    if _calibrated and not force:
        return NATIVE_W, NATIVE_H
    out = adb("shell", "wm size")
    sizes = re.findall(r"(\d+)x(\d+)", out)
    if sizes:
        w, h = (int(v) for v in sizes[-1])
        if (w, h) != (NATIVE_W, NATIVE_H):
            NATIVE_W, NATIVE_H = w, h
            log(f"设备分辨率 {w}x{h}（标定用的是 1220x2656，模板会按比例缩放）")
    _calibrated = True
    return NATIVE_W, NATIVE_H

# ---------------------------------------------------------------- adb 封装


def serial() -> str:
    """当前设备。优先用 env 自检选中的那台。"""
    s = (
        env.SERIAL
        or os.environ.get("PS_SERIAL")
        or env.load_config().get("serial")
    )
    if not s:
        raise RuntimeError("没有选定设备：先跑 python env.py 或 python app.py 做一次自检")
    return s


def adb(*args: str, binary: bool = False, timeout: int = 60):
    cmd = [env.ADB or "adb", "-s", serial(), *args]
    r = subprocess.run(cmd, capture_output=True, timeout=timeout)
    if binary:
        return r.stdout
    return r.stdout.decode("utf-8", "replace")


def shell(cmd: str) -> str:
    return adb("shell", cmd)


class Shot:
    """一帧截图，视图坐标与物理坐标之间互相换算。"""

    def __init__(self, img: Image.Image):
        self.img = img
        self.gray = np.asarray(img.convert("L"), dtype=np.float32)

    # ------- 坐标换算
    @staticmethod
    def _px(v: float, view_len: int, native_len: int) -> int:
        return int(round(v * native_len / view_len))

    def box(self, vx0, vy0, vx1, vy1):
        return (
            self._px(vx0, VIEW_W, NATIVE_W),
            self._px(vy0, VIEW_H, NATIVE_H),
            self._px(vx1, VIEW_W, NATIVE_W),
            self._px(vy1, VIEW_H, NATIVE_H),
        )

    def crop(self, vx0, vy0, vx1, vy1) -> np.ndarray:
        x0, y0, x1, y1 = self.box(vx0, vy0, vx1, vy1)
        return self.gray[y0:y1, x0:x1]

    def crop_rgb(self, vx0, vy0, vx1, vy1) -> Image.Image:
        x0, y0, x1, y1 = self.box(vx0, vy0, vx1, vy1)
        return self.img.crop((x0, y0, x1, y1))

    def save(self, name: str) -> str:
        path = os.path.join(SHOT_DIR, name if name.endswith(".png") else name + ".png")
        self.img.save(path)
        return path


def shot() -> Shot:
    """截图。走 exec-out 避免 Windows 下的 CRLF 破坏 PNG。"""
    data = adb("exec-out", "screencap", "-p", binary=True)
    if not data.startswith(b"\x89PNG"):
        # 兜底：先落盘再 pull
        tmp = "/sdcard/_ps_s.png"
        shell(f"screencap -p {tmp}")
        data = adb("pull", tmp, os.path.join(SHOT_DIR, "_tmp.png"), binary=True)
        with open(os.path.join(SHOT_DIR, "_tmp.png"), "rb") as f:
            data = f.read()
    from io import BytesIO

    return Shot(Image.open(BytesIO(data)).convert("RGB"))


def tap(vx: float, vy: float, dur: int = 0, what: str = ""):
    x = Shot._px(vx, VIEW_W, NATIVE_W)
    y = Shot._px(vy, VIEW_H, NATIVE_H)
    if dur:
        shell(f"input swipe {x} {y} {x} {y} {dur}")
    else:
        shell(f"input tap {x} {y}")
    log(f"tap {what or ''} view=({vx:.0f},{vy:.0f}) -> native=({x},{y})")
    time.sleep(0.55)


def key(code: int):
    shell(f"input keyevent {code}")
    time.sleep(0.55)


def text(s: str):
    shell(f'input text "{s}"')


# ---------------------------------------------------------------- 日志
#
# 每行同时写屏幕、data/logs/latest.log（覆盖，方便 tail -f）和带时间戳的归档。
# 用行缓冲，进程被 kill 也不会把最后几行吞在缓冲区里。

_log_files: list = []


def init_log(tag: str = "run") -> str:
    for fh in _log_files:
        try:
            fh.close()
        except Exception:
            pass
    _log_files.clear()
    latest = os.path.join(LOG_DIR, "latest.log")
    arch = os.path.join(LOG_DIR, f"{tag}-{time.strftime('%Y%m%d-%H%M%S')}.log")
    for path in (latest, arch):
        _log_files.append(open(path, "w", encoding="utf-8", buffering=1))
    return arch


def log(msg: str):
    line = f"[{time.strftime('%H:%M:%S')}] {msg}"
    print(line, flush=True)
    for fh in _log_files:
        fh.write(line + "\n")


# ---------------------------------------------------------------- 模板匹配
#
# 游戏是逐像素稳定的（同一个界面两次截图 md5 一致），所以不需要完整的
# 滑窗匹配：拿模板到"预期位置"附近做垂直/水平扫描，取最小平均绝对差即可。


def mad(a: np.ndarray, b: np.ndarray) -> float:
    if a.shape != b.shape:
        return 999.0
    return float(np.abs(a - b).mean())


def load_tpl(name: str) -> tuple[np.ndarray, tuple[int, int, int, int]]:
    """返回 (灰度模板, 视图坐标下的原始框)。"""
    with open(os.path.join(TPL_DIR, name + ".json"), "r", encoding="utf-8") as f:
        meta = json.load(f)
    img = Image.open(os.path.join(TPL_DIR, name + ".png")).convert("L")
    vx0, vy0, vx1, vy1 = meta["box"]
    # 模板是按 1220x2656 截的；换了分辨率就把模板缩放到当前设备对应尺寸，
    # 否则 cand.shape != tpl.shape，匹配永远返回 None。
    want_w = int(round((vx1 - vx0) * NATIVE_W / VIEW_W))
    want_h = int(round((vy1 - vy0) * NATIVE_H / VIEW_H))
    if want_w > 0 and want_h > 0 and img.size != (want_w, want_h):
        img = img.resize((want_w, want_h), Image.LANCZOS)
    return np.asarray(img, dtype=np.float32), tuple(meta["box"])


def save_tpl(name: str, s: Shot, vx0, vy0, vx1, vy1):
    s.crop_rgb(vx0, vy0, vx1, vy1).save(os.path.join(TPL_DIR, name + ".png"))
    with open(os.path.join(TPL_DIR, name + ".json"), "w", encoding="utf-8") as f:
        json.dump({"box": [vx0, vy0, vx1, vy1], "view": [VIEW_W, VIEW_H]}, f)
    log(f"模板已保存 {name} box=({vx0},{vy0},{vx1},{vy1})")


def find(name: str, s: Shot | None = None, span: int = 90, step: int = 2,
         threshold: float = 6.0, dx_span: int = 6) -> tuple[float, float] | None:
    """在模板原位置附近搜索，返回命中处的视图坐标（框中心）。

    span: 纵向搜索范围（视图像素），用于消化界面整体上下位移
    threshold: 平均绝对差阈值，越小越严格
    """
    s = s or shot()
    tpl, box = load_tpl(name)
    vx0, vy0, vx1, vy1 = box
    best = (999.0, 0, 0)
    for dx in range(-dx_span, dx_span + 1, 2):
        for dy in range(-span, span + 1, step):
            cand = s.crop(vx0 + dx, vy0 + dy, vx1 + dx, vy1 + dy)
            if cand.shape != tpl.shape:
                continue
            score = mad(cand, tpl)
            if score < best[0]:
                best = (score, dx, dy)
                if score < 1.0:
                    break
    score, dx, dy = best
    if score > threshold:
        return None
    cx = (vx0 + vx1) / 2 + dx
    cy = (vy0 + vy1) / 2 + dy
    log(f"命中 {name} score={score:.2f} at view=({cx:.0f},{cy:.0f})")
    return cx, cy


def tap_tpl(name: str, s: Shot | None = None, **kw) -> bool:
    pos = find(name, s, **kw)
    if not pos:
        return False
    tap(pos[0], pos[1], what=name)
    return True


# ---------------------------------------------------------------- 游戏流程

# 固定入口的坐标（视图坐标），全部实测
HOME_MENU = (250, 1040)        # 主页底部「選單」
MENU_COMMUNITY = (375, 820)    # 主選單「社群研究」（命中区偏下，812 会打空）
COMM_ADD_FRIEND = (356, 114)   # 社群研究右上角「新增好友」


def on_home(s: Shot | None = None) -> bool:
    s = s or shot()
    return find("nav_menu", s, span=40, threshold=8) is not None


def ensure_front() -> bool:
    out = shell("dumpsys window | grep mCurrentFocus")
    return PKG in out


def installed() -> bool:
    """这台设备装没装游戏。没装就别往下走，否则启动等 90 秒才失败。"""
    return "package:" in shell(f"pm path {PKG}")


def wake() -> bool:
    """点亮屏幕并解锁。返回屏幕是否已经亮着。

    手机放久了会 Dozing + 锁屏，这时 am start 拉起来的游戏被锁屏盖住，
    截图全黑，OCR 一个字都读不到，表现就是「启动超时 / 找不到开始按钮」。
    所以动游戏之前先把屏幕点亮、上滑解开。
    """
    out = shell("dumpsys power | grep mWakefulness=")
    awake = "Awake" in out
    if not awake:
        log("屏幕熄灭，先唤醒")
        key(224)  # KEYCODE_WAKEUP
        time.sleep(1.0)
    # 锁屏上滑 + 菜单键，两步都用不报错的方式发
    for _ in range(2):
        focus = shell("dumpsys window | grep mCurrentFocus")
        if "NotificationShade" not in focus and "StatusBar" not in focus:
            return True
        shell("input swipe 610 2100 610 800 200")
        time.sleep(0.9)
        key(82)  # KEYCODE_MENU，普通锁屏会直接解开
        time.sleep(0.9)
    focus = shell("dumpsys window | grep mCurrentFocus")
    ok = "NotificationShade" not in focus
    if not ok:
        log("锁屏没解开，可能设了密码")
    return ok


def keyguard_locked() -> bool:
    return "isKeyguardShowing=true" in shell("dumpsys window | grep isKeyguardShowing")


def shot_black(s: "Shot | None" = None) -> bool:
    """整屏全黑：锁屏（安全锁）时 screencap 就是纯黑，OCR 一个字都读不到。"""
    import numpy as np

    s = s or shot()
    return float(np.asarray(s.img.convert("L")).mean()) < 1.0


def wait_unlock(timeout: int = 90) -> bool:
    """等用户解锁。锁屏是安全锁时程序没法代劳，只能提示并等。"""
    if not keyguard_locked() and not shot_black():
        return True
    print("\n手机锁屏了，screencap 出来是纯黑，读不到任何界面。", flush=True)
    print("请在手机上解锁（有密码/图案的话程序解不开），解锁后会自动继续…", flush=True)
    print("想让屏幕一直亮着：adb shell svc power stayon usb", flush=True)
    t0 = time.time()
    while time.time() - t0 < timeout:
        time.sleep(3)
        if not keyguard_locked() and not shot_black():
            log("已解锁")
            return True
    print("等超时了，还是锁着。", flush=True)
    return False


def force_restart(wait_start: int = 90, wait_home: int = 60) -> bool:
    """确定性入口：杀掉进程重新进游戏，直到出现主页。

    1. force-stop 让游戏状态归零（避免带着上一次的弹窗/滚动位置继续操作）
    2. 重新拉起，等"點擊來開始"
    3. 点开始，等主页
    """
    wake()
    if not wait_unlock():
        log("设备一直锁着，放弃本次启动")
        return False
    log("force-stop 游戏")
    shell(f"am force-stop {PKG}")
    time.sleep(1.5)
    shell(f"am start -n {ACTIVITY}")
    log("等待启动完成（约 30s）")

    t0 = time.time()
    while time.time() - t0 < wait_start:
        time.sleep(4)
        s = shot()
        if find("start_bar", s, span=40, threshold=8):
            break
    else:
        log("启动超时，未找到点击开始按钮")
        return False

    tap_tpl("start_bar")
    # 开始画面本身是「点击任意处」，点中央最稳（模板位置会随页面缩放浮动）
    tap(250, 600, what="开始画面中央")
    log("等待主页")
    t0 = time.time()
    while time.time() - t0 < wait_home:
        time.sleep(5)
        s = shot()
        if find("nav_menu", s, span=60, threshold=8):
            log("已进入主页")
            return True
        if time.time() - t0 > 15:
            tap(250, 600, what="重试开始")
            t0 = time.time() - 14
    log("主页加载超时")
    return False


def close_popups(max_tries: int = 4) -> None:
    """通用弹窗关闭：OK / 確定 / 關閉 之类的按钮。"""
    for _ in range(max_tries):
        s = shot()
        for name in ("btn_ok", "btn_close"):
            try:
                load_tpl(name)
            except FileNotFoundError:
                continue
            if tap_tpl(name, s, span=250, threshold=8):
                time.sleep(1.2)
                break
        else:
            return


# ---------------------------------------------------------------- CLI


def cli(argv):
    cmd = argv[1] if len(argv) > 1 else "help"
    if cmd == "shot":
        s = shot()
        print(s.save(argv[2] if len(argv) > 2 else "now"))
    elif cmd == "tpl":  # tpl NAME vx0 vy0 vx1 vy1
        s = shot()
        save_tpl(argv[2], s, *[float(v) for v in argv[3:7]])
    elif cmd == "find":
        pos = find(argv[2], span=int(argv[3]) if len(argv) > 3 else 90)
        print(pos)
    elif cmd == "tap":
        tap(float(argv[2]), float(argv[3]))
    elif cmd == "restart":
        print(force_restart())
    else:
        print(__doc__)


if __name__ == "__main__":
    cli(sys.argv)
