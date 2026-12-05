#!/bin/bash
# Voice Bridge 켜기: 커넥터 프로그램과 터널을 뒤에서 띄운다. 끌 때는 stop.sh
cd "$(dirname "$0")" || exit 1
umask 077
mkdir -p .run

# pid 파일에 적힌 번호가 정말 그 프로그램인지 확인한다 ($1=pid 파일, $2=명령에 들어 있어야 할 글자)
running() {
  [ -f "$1" ] && ps -p "$(cat "$1")" -o command= 2>/dev/null | grep -q "$2"
}

if running .run/server.pid "server.py" || running .run/tunnel.pid "cloudflared"; then
  echo "이미 켜져 있어요(한쪽만 남아 있을 수도 있어요). ./stop.sh 로 끈 뒤 다시 켜 주세요."
  exit 1
fi

nohup .venv/bin/python server.py > .run/server.log 2>&1 &
echo $! > .run/server.pid

# 8766번 문이 방금 띄운 프로그램으로 열릴 때까지 최대 15초 기다린다
ok=""
for _ in $(seq 15); do
  sleep 1
  if [ "$(lsof -nP -iTCP:8766 -sTCP:LISTEN -t 2>/dev/null)" = "$(cat .run/server.pid)" ]; then
    ok=1
    break
  fi
  running .run/server.pid "server.py" || break
done
if [ -z "$ok" ]; then
  echo "커넥터가 시작되지 못했어요. 이유:"
  tail -5 .run/server.log
  ./stop.sh > /dev/null
  exit 1
fi

nohup cloudflared tunnel --config tunnel.yml run > .run/tunnel.log 2>&1 &
echo $! > .run/tunnel.pid
sleep 3
if ! running .run/tunnel.pid "cloudflared"; then
  echo "터널이 시작되지 못했어요. 이유:"
  tail -5 .run/tunnel.log
  ./stop.sh > /dev/null
  exit 1
fi
# 커넥터 주소는 .env 의 PUBLIC_URL 에서 읽는다(값이 없으면 주소 없이 알린다)
public_url=$(sed -n 's/^PUBLIC_URL=//p' .env 2>/dev/null | tail -1 | tr -d "\"' ")
if [ -n "$public_url" ]; then
  echo "켰어요. 커넥터 주소: $public_url/mcp"
else
  echo "켰어요."
fi

# 켠 뒤 점검 세 가지: 모드 경로, 예약 작업 파일, 접수 대화
.venv/bin/python - <<'PY'
import json
from pathlib import Path

import bridge
import sessions

home = Path.home()
설정 = (home / ".claude" / "settings.json").read_text() if (home / ".claude" / "settings.json").is_file() else ""
print("모드 경로가 전역 설정에 있어요." if "mods/voice-bridge" in 설정
      else "전역 설정에 모드 경로가 없어요. 대화에 글을 넣지 못해요.")

config = json.loads(Path("config.json").read_text())
빠진 = [name for name in config["folders"].values()
        if not (home / ".claude" / "scheduled-tasks" / name / "SKILL.md").is_file()]
if not config["folders"]:
    print("새 대화 열기는 꺼져 있어요(설정 파일의 folders 가 비어 있음).")
else:
    print("예약 작업 파일이 모두 있어요." if not 빠진 else "예약 작업 파일이 없어요: " + ", ".join(빠진))

접수 = next((c for c in sessions.load_cards() if c.local_id == config["reception"]), None)
if 접수 is not None and bridge.alive(접수.cli_id) is not None:
    print("접수 대화가 깨어 있어요.")
else:
    print("접수 대화가 잠들어 있어요. 클로드 앱에서 '음성 접수' 대화에 아무 글이나 보내 깨워 주세요. "
          "그때까지 새 대화 열기와 잠든 대화 깨우기는 안 돼요.")
PY
