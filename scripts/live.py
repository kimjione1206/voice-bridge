"""맥 안에서 모드를 손으로 시험할 때 쓴다. 커넥터 서버 없이 on.json 을 갱신하고 쪽지를 놓아 결과를 본다.

  python3 scripts/live.py on                     # on.json 을 10초마다 갱신(뒤에서 돈다)
  python3 scripts/live.py off                    # 갱신을 멈추고 on.json 을 지운다
  python3 scripts/live.py note <cli_id> <kind> [열쇠=값 ...] [--ttl 초] [--wait 초] [--stale]
  python3 scripts/live.py show <cli_id>          # alive 와 outbox 를 찍는다
"""

import json
import os
import secrets
import signal
import subprocess
import sys
import time
from pathlib import Path

BASE = Path.home() / ".claude" / "voice-bridge"
PID = BASE / ".live-on.pid"


def now_ms() -> int:
    return int(time.time() * 1000)


def write(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False))
    tmp.replace(path)


def on_loop() -> None:
    while True:
        write(BASE / "on.json", {"pid": os.getpid(), "at": now_ms()})
        time.sleep(10)


def main() -> None:
    cmd = sys.argv[1] if len(sys.argv) > 1 else ""
    if cmd == "on":
        for name in ("inbox", "outbox", "alive", "state", "log"):
            (BASE / name).mkdir(parents=True, exist_ok=True)
        os.chmod(BASE, 0o700)
        child = subprocess.Popen([sys.executable, __file__, "_loop"], start_new_session=True,
                                 stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        PID.write_text(str(child.pid))
        print("켰어요")
    elif cmd == "_loop":
        on_loop()
    elif cmd == "off":
        if PID.exists():
            try:
                os.kill(int(PID.read_text()), signal.SIGTERM)
            except (ProcessLookupError, ValueError):
                pass
            PID.unlink()
        (BASE / "on.json").unlink(missing_ok=True)
        print("껐어요")
    elif cmd == "note":
        cli_id, kind, rest = sys.argv[2], sys.argv[3], sys.argv[4:]
        ttl, wait, stale, fields = 30, 30, False, {}
        while rest:
            a = rest.pop(0)
            if a == "--ttl":
                ttl = int(rest.pop(0))
            elif a == "--wait":
                wait = int(rest.pop(0))
            elif a == "--stale":
                stale = True
            else:
                k, v = a.split("=", 1)
                fields[k] = v
        at = now_ms()
        note = BASE / "inbox" / cli_id / f"{at}-{secrets.token_hex(2)}.json"
        expires = at - 1000 if stale else at + ttl * 1000
        write(note, {"kind": kind, "at": at, "expires_at": expires, **fields})
        print("쪽지:", note.name)
        done = note.with_name(note.name + ".done")
        end = time.time() + wait
        last = None
        while time.time() < end:
            if done.exists():
                try:
                    cur = json.loads(done.read_text())
                except json.JSONDecodeError:
                    cur = None
                if cur != last:
                    print("결과:", json.dumps(cur, ensure_ascii=False)[:600])
                    last = cur
                if cur and cur.get("status") not in ("working", "accepted"):
                    return
            time.sleep(0.5)
        print("기다림 끝:", "마지막 상태 " + str(last.get("status")) if last else ".done 이 생기지 않음")
    elif cmd == "show":
        cli_id = sys.argv[2]
        for name in ("alive", "outbox"):
            p = BASE / name / f"{cli_id}.json"
            print(name + ":", p.read_text()[:700] if p.exists() else "없음")
    else:
        print(__doc__)


if __name__ == "__main__":
    main()
