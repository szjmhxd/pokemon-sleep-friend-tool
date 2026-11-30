"""运行环境自检：adb 在哪、装不装、连的是哪台设备

启动顺序
--------
1. 找 adb：环境变量 ADB_PATH -> config.json -> PATH -> 常见安装目录
2. 找不到就装：可以指定目录自动下载 platform-tools，也可以手动指路
3. 找设备：adb devices；没有就按有线/无线两种情况给操作步骤
4. 记住选择：adb 路径和设备序列号写进 config.json，下次不再问

config.json 不入库（含本机路径），格式：

    {"adb_path": "D:/environment/platform-tools/adb.exe",
     "serial": "192.168.2.44:5555"}
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import time
import zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
CONFIG = os.path.join(HERE, "config.json")
DL_DIR_DEFAULT = os.path.join(os.path.expanduser("~"), "platform-tools")

# 三个源都可用，按顺序试；googledownloads.cn 是国内官方镜像
DL_URLS = [
    "https://googledownloads.cn/android/repository/platform-tools-latest-windows.zip",
    "https://dl.google.com/android/repository/platform-tools-latest-windows.zip",
    "https://mirrors.cloud.tencent.com/AndroidSDK/platform-tools-latest-windows.zip",
]

_IS_WIN = os.name == "nt"
ADB_NAME = "adb.exe" if _IS_WIN else "adb"

# 运行时状态，由 ensure() 填
ADB: str = "adb"
SERIAL: str | None = None


# ---------------------------------------------------------------- 配置


def load_config() -> dict:
    try:
        with open(CONFIG, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}


def save_config(**kw) -> None:
    cfg = load_config()
    cfg.update({k: v for k, v in kw.items() if v is not None})
    with open(CONFIG, "w", encoding="utf-8") as f:
        json.dump(cfg, f, ensure_ascii=False, indent=2)


def ask(prompt: str, default: str = "") -> str:
    try:
        s = input(prompt).strip().strip('"').strip("'")
    except (EOFError, KeyboardInterrupt):
        print()
        return default
    return s or default


# ---------------------------------------------------------------- 找 adb


def _candidates() -> list[str]:
    out: list[str] = []
    for p in (
        os.environ.get("ADB_PATH", ""),
        load_config().get("adb_path", ""),
        shutil.which("adb") or "",
    ):
        if p:
            out.append(p)

    local = os.environ.get("LOCALAPPDATA", "")
    home = os.path.expanduser("~")
    dirs = [
        os.path.join(local, "Android", "Sdk", "platform-tools"),
        os.path.join(home, "AppData", "Local", "Android", "Sdk", "platform-tools"),
        os.path.join(home, "platform-tools"),
        r"C:\platform-tools",
        r"C:\adb",
        r"D:\platform-tools",
        r"D:\environment\platform-tools",
        r"E:\platform-tools",
    ]
    for d in dirs:
        if d:
            out.append(os.path.join(d, ADB_NAME))
    return out


def adb_version(path: str) -> str | None:
    """能跑通就返回版本号，否则 None。"""
    if not path:
        return None
    if path != "adb" and not os.path.isfile(path):
        return None
    try:
        r = subprocess.run([path, "version"], capture_output=True, timeout=15)
    except Exception:
        return None
    txt = (r.stdout or b"").decode("utf-8", "replace")
    if r.returncode != 0 or "Android Debug Bridge" not in txt:
        return None
    for line in txt.splitlines():
        if line.startswith("Version"):
            return line.split()[1] if len(line.split()) > 1 else txt.strip()
    return txt.splitlines()[0]


def find_adb() -> str | None:
    seen = set()
    for p in _candidates():
        if p in seen:
            continue
        seen.add(p)
        if adb_version(p):
            return p
    return None


# ---------------------------------------------------------------- 装 adb


def download_platform_tools(dest_dir: str) -> str | None:
    """下载官方 platform-tools 并解压，返回 adb 路径。"""
    import urllib.request

    dest_dir = os.path.abspath(os.path.expanduser(dest_dir))
    os.makedirs(dest_dir, exist_ok=True)
    zp = os.path.join(dest_dir, "platform-tools.zip")

    for url in DL_URLS:
        print(f"  下载 {url}")
        try:
            with urllib.request.urlopen(url, timeout=30) as r, open(zp, "wb") as f:
                total = int(r.headers.get("Content-Length") or 0)
                got = 0
                mark = 0
                while True:
                    buf = r.read(256 * 1024)
                    if not buf:
                        break
                    f.write(buf)
                    got += len(buf)
                    if got - mark >= 5 * 1024 * 1024:
                        mark = got
                        pct = f" {got * 100 // total}%" if total else ""
                        print(f"    {got / 1048576:.0f} MB{pct}", flush=True)
            print(f"  下载完成 {got / 1048576:.1f} MB")
            break
        except Exception as e:
            print(f"  失败：{e}")
            if os.path.exists(zp):
                os.remove(zp)
    else:
        print("  三个下载源都不通，改用手动安装（见下）")
        return None

    try:
        with zipfile.ZipFile(zp) as z:
            z.extractall(dest_dir)
    except Exception as e:
        print(f"  解压失败：{e}")
        return None
    finally:
        try:
            os.remove(zp)
        except Exception:
            pass

    # zip 里是 platform-tools/ 一层目录
    for root, _dirs, files in os.walk(dest_dir):
        if ADB_NAME in files:
            return os.path.join(root, ADB_NAME)
    print("  解压后没找到 adb")
    return None


def manual_help() -> None:
    print("""
手动安装 adb（任选一种）
  1. 下载 platform-tools 压缩包，解压到任意目录，把该目录填到下面：
     https://googledownloads.cn/android/repository/platform-tools-latest-windows.zip
  2. 装 Android Studio，SDK Manager 里勾 Android SDK Platform-Tools
  3. 包管理器：winget install Google.PlatformTools
              或 scoop install adb / choco install adb

装好后重新运行本程序，也可以先设环境变量：
    set ADB_PATH=D:\\platform-tools\\adb.exe
""")


def ensure_adb(interactive: bool = True) -> str | None:
    global ADB
    p = find_adb()
    if p:
        ADB = p
        save_config(adb_path=p if p != "adb" else None)
        print(f"adb      {p}  ({adb_version(p)})")
        return p

    print("\n没有找到 adb。\n")
    if not interactive:
        manual_help()
        return None

    while True:
        print("  1  自动下载 platform-tools（可指定目录）")
        print("  2  我本机已经装了，告诉你在哪个目录")
        print("  3  看手动安装步骤")
        print("  0  退出")
        c = ask("选择: ", "1")
        if c == "0":
            return None
        if c == "3":
            manual_help()
            continue
        if c == "1":
            d = ask(f"安装到哪个目录（回车用 {DL_DIR_DEFAULT}）: ", DL_DIR_DEFAULT)
            got = download_platform_tools(d)
            if got and adb_version(got):
                ADB = got
                save_config(adb_path=got)
                print(f"adb      {got}  ({adb_version(got)})")
                print("已记到 config.json，下次不再问。")
                return got
            print("自动安装没成功，换手动方式试试。")
            continue
        if c == "2":
            d = ask("adb 所在目录或 adb.exe 完整路径: ")
            if not d:
                continue
            cand = d if os.path.isfile(d) else os.path.join(d, ADB_NAME)
            if adb_version(cand):
                ADB = cand
                save_config(adb_path=cand)
                print(f"adb      {cand}  ({adb_version(cand)})")
                return cand
            print(f"这个路径下跑不起来 adb：{cand}")
            continue


# ---------------------------------------------------------------- 找设备


def run(args: list[str], timeout: int = 30) -> str:
    try:
        r = subprocess.run(args, capture_output=True, timeout=timeout)
    except Exception as e:
        return f"__ERR__ {e}"
    return (r.stdout or b"").decode("utf-8", "replace") + (
        r.stderr or b""
    ).decode("utf-8", "replace")


def list_devices() -> list[dict]:
    """返回 [{serial, state, model}]，state 可能是 device / unauthorized / offline。"""
    out = run([ADB, "devices", "-l"])
    rows = []
    for line in out.splitlines():
        line = line.strip()
        if not line or line.startswith("List of devices") or line.startswith("*"):
            continue
        parts = line.split()
        if len(parts) < 2:
            continue
        row = {"serial": parts[0], "state": parts[1], "model": ""}
        for p in parts[2:]:
            if p.startswith("model:"):
                row["model"] = p[6:]
        rows.append(row)
    return rows


def connect_help() -> None:
    print("""
没检测到可用设备。按连接方式操作：

有线
  1. 手机 设置 → 关于手机 → 连点「版本号」7 次，打开开发者选项
  2. 开发者选项里打开「USB 调试」
  3. 数据线连电脑，手机弹「允许 USB 调试吗」→ 勾「一律允许」并确定
  4. 如果只充电不识别，把 USB 模式从「仅充电」改成「文件传输」

无线（手机和电脑在同一个 Wi-Fi）
  1. 手机 开发者选项 → 无线调试 → 打开
  2. 点「使用配对码配对设备」，记下 IP:端口 和 6 位配对码
     ※ 配对端口和连接端口不是同一个
  3. 本程序里选 1 配对（adb pair），再选 2 连接（adb connect）
  4. Android 10 及以下没有无线调试，需要先有线连一次：
     adb tcpip 5555，然后拔线，adb connect 手机IP:5555
""")


PKG = "jp.pokemon.pokemonsleep"


def package_installed(serial: str) -> bool:
    out = run([ADB, "-s", serial, "shell", "pm", "path", PKG], timeout=20)
    return "package:" in out


def screen_size(serial: str) -> tuple[int, int] | None:
    out = run([ADB, "-s", serial, "shell", "wm", "size"], timeout=20)
    sizes = [tuple(int(v) for v in m) for m in re.findall(r"(\d+)x(\d+)", out)]
    return sizes[-1] if sizes else None


def pick_device(good: list[dict], remembered: str | None, interactive: bool) -> dict:
    """列出所有在线设备让用户选。默认项 = 上次用过的（回车即用）。"""
    if not interactive:
        hit = next((r for r in good if r["serial"] == remembered), None)
        return hit or good[0]

    default = next(
        (i for i, r in enumerate(good, 1) if r["serial"] == remembered), 1
    )
    print(f"\n检测到 {len(good)} 台设备：")
    for i, r in enumerate(good, 1):
        mark = "  ← 上次用的" if r["serial"] == remembered else ""
        print(f"  {i}  {r['serial']:24s} {r['model'] or '-':16s}{mark}")

    while True:
        c = ask(f"用哪台？1-{len(good)}（回车用第 {default} 台）: ", str(default))
        if c.isdigit() and 1 <= int(c) <= len(good):
            return good[int(c) - 1]
        print(f"  请输入 1-{len(good)} 之间的数字")


def check_target(serial: str, interactive: bool = True) -> tuple[bool, str]:
    """选定设备之后先验一遍：游戏装没装、分辨率对不对。

    「装了」这件事必须自己确认：之前踩过在另一台没装游戏的手机上跑，
    程序照样 force-stop、等 90 秒启动超时，报的错跟真实原因完全无关。
    """
    if not package_installed(serial):
        print(f"\n这台设备（{serial}）没有装 Pokémon Sleep（{PKG}）。")
        if not interactive:
            return False, "目标设备上没有安装游戏"
        print("  换个装好游戏的设备，或者先在手机上把游戏装好。")
        return False, "目标设备上没有安装游戏"

    size = screen_size(serial)
    if size:
        print(f"游戏     {PKG}  已安装")
        print(f"屏幕     {size[0]}x{size[1]}")
        if size != (1220, 2656):
            print(f"         注意：模板是按 1220x2656 标定的，坐标会按比例换算，"
                  f"个别步骤可能认不出来（会存现场截图）")
    else:
        print(f"游戏     {PKG}  已安装（读不到屏幕分辨率，按 1220x2656 处理）")
    return True, ""


def ensure_device(interactive: bool = True) -> str | None:
    global SERIAL
    cfg = load_config()
    remembered = os.environ.get("PS_SERIAL") or cfg.get("serial")

    for attempt in range(3):
        rows = list_devices()
        good = [r for r in rows if r["state"] == "device"]

        if good:
            chosen = pick_device(good, remembered, interactive)
            SERIAL = chosen["serial"]
            save_config(serial=SERIAL, model=chosen["model"] or "")
            print(f"设备     {SERIAL}  {chosen['model']}")

            ok, _why = check_target(SERIAL, interactive)
            if ok:
                return SERIAL
            if not interactive:
                return None
            # 选错设备了，回去重选
            remembered = None
            continue

        # 没有可用设备
        bad = [r for r in rows if r["state"] != "device"]
        if bad:
            for r in bad:
                if r["state"] == "unauthorized":
                    print(f"\n{r['serial']} 未授权：手机屏幕上点「允许 USB 调试」再回车重试。")
                elif r["state"] == "offline":
                    print(f"\n{r['serial']} 离线：拔插数据线，或 adb reconnect offline。")

        if not interactive:
            connect_help()
            return None

        print("\n没有可用设备。")
        print("  1  adb pair 配对（无线调试第一步）")
        print("  2  adb connect 连接（已知 IP:端口）")
        print("  3  看连接步骤")
        print("  r  重新检测")
        print("  0  退出")
        c = ask("选择: ", "r")
        if c == "0":
            return None
        if c == "3":
            connect_help()
            continue
        if c == "1":
            addr = ask("配对地址 IP:端口（手机「使用配对码配对设备」里显示的）: ")
            code = ask("6 位配对码: ")
            if addr and code:
                print(run([ADB, "pair", addr, code]).strip() or "无输出")
        elif c == "2":
            addr = ask("连接地址 IP:端口（如 192.168.1.23:5555）: ")
            if addr:
                print(run([ADB, "connect", addr]).strip() or "无输出")
        # 循环回去重新检测
        time.sleep(0.5)

    print("设备还是没就绪。")
    return None


# ---------------------------------------------------------------- 总入口


def ensure(interactive: bool = True) -> str | None:
    """找 adb + 找设备，成功返回序列号。"""
    if not ensure_adb(interactive):
        return None
    return ensure_device(interactive)


if __name__ == "__main__":
    print("adb  ->", ensure_adb())
    print("设备 ->", ensure_device())
    print("配置 ->", CONFIG, load_config())
