"""맥 안에서 도구 하나를 손으로 불러 본다. config.json 을 읽고, 도는 동안 on.json 을 갱신하며 결과를 찍는다.

  uv run python scripts/try_local.py list_sessions
  uv run python scripts/try_local.py send_prompt '{"session": "보고서", "text": "해 줘"}'
  uv run python scripts/try_local.py get_images '{"session": "게임"}'
"""

import asyncio
import base64
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from fastmcp.tools import ToolResult  # noqa: E402

import bridge  # noqa: E402
import tools  # noqa: E402

ON_FRESH_MS = 30_000
NAMES = ("list_sessions", "get_reports", "get_detail", "send_prompt", "new_session", "stop_session", "get_images")


def server_is_on() -> bool:
    """다른 프로그램(진짜 서버)이 쓴 신선한(30초 안) on.json 이 있는가."""
    try:
        data = json.loads((bridge.BASE / "on.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    if not isinstance(data, dict):
        return False
    at = data.get("at")
    return data.get("pid") != os.getpid() and isinstance(at, (int, float)) and bridge.now_ms() - at <= ON_FRESH_MS


async def keep_on() -> None:
    while True:
        bridge.touch_on()
        await asyncio.sleep(10)


async def main() -> None:
    if len(sys.argv) < 2 or sys.argv[1] not in NAMES:
        print(__doc__)
        print("도구 이름:", ", ".join(NAMES))
        return
    args = json.loads(sys.argv[2]) if len(sys.argv) > 2 else {}
    tools.CONFIG = tools.load_config(ROOT / "config.json")
    bridge.ensure_dirs()
    borrowed = server_is_on()  # 서버가 켜져 있으면 그 on.json 을 쓰지도 지우지도 않는다
    if borrowed:
        print("서버가 켜져 있어 on.json 은 그대로 둬요.")
    on = None if borrowed else asyncio.create_task(keep_on())
    try:
        result = await getattr(tools, sys.argv[1])(**args)
        if isinstance(result, ToolResult):  # get_images: 첫 블록은 글, 나머지는 그림
            text, *images = result.content
            print(json.dumps(json.loads(text.text), ensure_ascii=False, indent=2))
            for n, image in enumerate(images, start=1):
                print(f"그림 {n}: {len(base64.b64decode(image.data))}바이트")
        else:
            print(json.dumps(result, ensure_ascii=False, indent=2))
        if tools._background:  # new_session 이 뒤에서 아직 돌면 끝까지 본다
            print("뒤에서 새 대화를 여는 중이에요. 끝날 때까지 기다려요.")
            await asyncio.wait(tools._background)
            print("new.json:", json.dumps(bridge.new_status(), ensure_ascii=False))
    finally:
        if on is not None:
            on.cancel()
            bridge.clear_on()


if __name__ == "__main__":
    asyncio.run(main())
