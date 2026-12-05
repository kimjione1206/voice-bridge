#!/bin/bash
# Voice Bridge 끄기: 터널과 커넥터 프로그램을 멈춘다
cd "$(dirname "$0")" || exit 1

# pid 파일의 번호가 정말 그 프로그램일 때만 끈다 ($1=이름, $2=명령에 들어 있어야 할 글자)
stop_one() {
  local file=".run/$1.pid"
  [ -f "$file" ] || return
  local pid
  pid="$(cat "$file")"
  if ps -p "$pid" -o command= 2>/dev/null | grep -q "$2"; then
    kill "$pid"
  fi
  rm -f "$file"
}

stop_one tunnel "cloudflared"
stop_one server "server.py"
# 커넥터가 스스로 지우지 못하고 끝났을 때를 대비해 켜짐 표시를 지운다(없으면 모드가 쪽지를 건드리지 않는다)
rm -f "$HOME/.claude/voice-bridge/on.json"
echo "껐어요."
