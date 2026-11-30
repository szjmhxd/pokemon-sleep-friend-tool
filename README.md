# Pokémon Sleep 好友批处理

用 adb 驱动 Pokémon Sleep 的社群研究页，做两件事：清理长期不上线的好友，批量发送好友申请。所有界面操作都基于截图模板匹配，不依赖 root，也不修改游戏数据。

好友代码来源：[fcswap · Pokémon Sleep](https://www.fcswap.com/game/pokemon-sleep/)——玩家互相交换研究者代码的站点。提交自己的 12 位代码后，页面返回 BUMPED CODES 与 CODES 两张表，`fetch.sh` 复刻这个请求并解析结果。

> 本仓库只包含脚本与脱敏后的流程截图，不包含任何账号凭据。请自行评估使用频率与账号风险。

## 效果

| 清好友 | 加好友 |
| --- | --- |
| ![好友名单中 7 天未登录的两行](docs/01-friend-list-7days.png) | ![发送成功](docs/05-sent.png) |

## 流程拆解

游戏内的好友逻辑分散在两个地方，脚本对应两条链路。

**清理**：主页 → 選單 → 社群研究 → 好友名單 → 逐条查看「狀態」→ 滚动详情卡 → 從好友刪除 → 确认。好友条目上的时间标签直接给出「1天以内 / 7天以前」，据此决定去留。

![社群研究页](docs/02-community.png)

**添加**：社群研究 → 新增好友 → 輸入研究者代碼 → 输入 12 位数字 → 確定 → 搜尋 → 申請 → OK。

| 追加好友页 | 搜尋結果 | 傳送成功 |
| --- | --- | --- |
| ![追加好友](docs/03-add-friend-page.png) | ![搜尋結果](docs/04-search-result.png) | ![傳送成功](docs/05-sent.png) |

## 为什么每次都要冷启动

游戏里没有稳定的「回主页」按钮，返回键在不同层的响应也不一致：在好友详情卡里按 BACK 关的是卡片，在社群研究页按 BACK 退的是整个社群模块。带着上一次的弹窗或滚动位置继续操作，点击就会落在错误的控件上。

所以每条申请结束后校验当前是否停在「用戶資訊＆追加好友」页，回不去就 `force-stop` 重进：

```text
am force-stop jp.pokemon.pokemonsleep
am start -n jp.pokemon.pokemonsleep/.commonutility.UnityPlayerActivity
等「點擊來開始」→ 点中央 → 等主页（nav_menu 模板命中）
```

冷启动约 40 秒，比在弹窗里猜返回层级更可靠。

## 日志

每行同时写屏幕、`data/logs/latest.log`（每次运行覆盖）和带时间戳的归档 `data/logs/run-YYYYmmdd-HHMMSS.log`。文件用行缓冲打开，进程被 kill 也不会丢最后几行。

```bash
tail -f data/logs/latest.log      # 实时看当前在点哪、命中哪个模板
```

日志粒度到每次点击，含视图坐标与换算后的物理坐标：

```text
[13:17:05] tap 搜尋 view=(357,655) -> native=(871,1599)
[13:17:09] 命中 apply_btn score=0.00 at view=(401,533)
[13:17:09] 记录 2848-6268-4117 -> started
[13:17:16] 记录 2848-6268-4117 -> sent
```

## 防重复

`data/sent.jsonl` 是 append-only 的流水，一条代码可能对应多行，按状态解释：

| 状态 | 写入时机 | 续跑时 |
| --- | --- | --- |
| `started` | 点击「申請」**之前** | 跳过，并在 `--status` 中单列 |
| `sent` | 看到「傳送成功」并关掉 OK 之后 | 跳过 |
| `not_found` | 搜尋后没有「申請」按钮 | 跳过，重试无意义 |
| `error` | 搜尋未执行或异常 | 重试，最多 2 次 |

`started` 是关键：如果只在整条流程结束后才记录，进程在「点申請」与「写记录」之间被终止，重跑就会把同一条发两遍。先写意图、后写结果，最坏情况是漏发一条（可人工核对），而不是重复骚扰对方。

查看进度不需要连接设备：

```bash
python add_friends.py --status
```

```text
目标总数 85
  已发送 sent      36
  中断待确认 started 0
  失败 error       0
  查无此人 not_found 0
  未处理           49
```

## 运行

依赖：Python 3.10+、`numpy`、`pillow`、`adb` 在 PATH 中，设备已授权。

```bash
pip install numpy pillow

bash fetch.sh                    # 抓取并解析好友代码 -> data/codes.json
python psleep.py shot check      # 试截一张，确认连接正常
python add_friends.py --status   # 看还有多少没发
python add_friends.py --limit 5  # 先跑 5 条
python add_friends.py            # 跑完剩余
```

`run_batch.sh` 是另一条路径：每条申请起一个独立进程并加 `timeout`，单条卡死不会拖住整批。

## 实现要点

**坐标用视图空间。** 所有对外坐标统一写成 500×1088，内部换算到物理分辨率 1220×2656。换设备只改 `psleep.NATIVE_W/H`，流程代码不动。

**模板匹配不做全图滑窗。** 同一界面两次截图逐像素一致（md5 相同），所以只需在模板原位附近做纵向扫描，取平均绝对差最小的位置。`find()` 的 `span` 用来消化界面整体上下位移，`threshold` 控制严格程度——按钮位置固定的场景给 6，跨页面复用的模板给 8～10。

**输入要逐字符。** `input text` 一次发 12 位会掉字符，改成每位一条 `input text`，间隔 220ms。

## 已知限制

- 分辨率与 UI 强绑定：游戏改版后需要重新用 `psleep.py tpl` 存模板。
- 仅在 1220×2656（Android）上验证过，其他分辨率需重存模板并复核坐标。
- 好友数有上限，申请过多会被拒绝；建议分批、留间隔。
- 自动化操作存在账号风险，频率与规模自行控制。

## 许可

MIT。好友代码数据归 [fcswap](https://www.fcswap.com/game/pokemon-sleep/) 及其提交者所有，本项目仅做请求与解析。
