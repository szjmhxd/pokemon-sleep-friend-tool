#!/bin/bash
# 逐条发送好友申请。
# 每条独立进程 + timeout，单条卡死不会拖住整批；进度靠 data/sent.jsonl 续跑。
cd "$(dirname "$0")" || exit 1
N=${1:-80}
for i in $(seq 1 "$N"); do
  timeout 75 python -u add_friends.py --limit 1 >> data/batch.log 2>&1
  rc=$?
  if [ $rc -ne 0 ]; then
    echo "[$(date +%T)] 单条异常 rc=$rc，清理界面后继续" >> data/batch.log
    adb -s 192.168.2.44:5555 shell input keyevent 4
  fi
  sleep 1
done
echo "[$(date +%T)] 批次结束" >> data/batch.log
