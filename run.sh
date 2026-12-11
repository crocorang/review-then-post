#!/usr/bin/env bash
# usage: ./run.sh start|check|stop|status   (check = start if not running; safe to repeat)
cd "$(dirname "$0")"
mkdir -p state
if [ -f .env ]; then set -a; . ./.env; set +a; fi  # optional local config, gitignored
PID=state/bot.pid
: "${REVIEWPOST_TOKEN_FILE:=$PWD/state/token}"; export REVIEWPOST_TOKEN_FILE
running() { [ -f "$PID" ] && kill -0 "$(cat "$PID")" 2>/dev/null; }
case "${1:-check}" in
  start|check)
    if running; then echo "running pid $(cat $PID)"; exit 0; fi
    nohup python3 -u bot.py >> state/bot.log 2>&1 &
    echo $! > "$PID"; sleep 1
    if running; then echo "started pid $(cat $PID)"
    else rm -f "$PID"; echo "failed to start, last log lines:"; tail -n 5 state/bot.log; exit 1; fi;;
  stop) running && kill "$(cat $PID)"; rm -f "$PID"; echo stopped;;
  status) running && echo "running pid $(cat $PID)" || { echo "not running"; exit 1; };;
esac
