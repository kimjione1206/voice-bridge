import asyncio
import json
import os
import re
import shutil
import time

import pytest

import bridge


@pytest.fixture(autouse=True)
def base(tmp_path, monkeypatch):
    # 진짜 ~/.claude/voice-bridge 는 건드리지 않는다
    폴더 = tmp_path / "voice-bridge"
    monkeypatch.setattr(bridge, "BASE", 폴더)
    bridge.ensure_dirs()
    return 폴더


def 권한(path):
    return os.stat(path).st_mode & 0o777


def test_write_note_모양(base):
    전 = bridge.now_ms()
    note = bridge.write_note("cli-a", "prompt", 30, text="가")
    assert note.parent == base / "inbox" / "cli-a"
    assert re.fullmatch(r"(\d+)-[0-9a-f]{4}\.json", note.name)
    A = int(note.name.split("-")[0])
    assert 전 <= A <= bridge.now_ms()
    assert json.loads(note.read_text()) == {"kind": "prompt", "text": "가", "at": A, "expires_at": A + 30000}
    assert 권한(note) == 0o600
    assert 권한(note.parent) == 0o700
    for 이름 in ("inbox", "outbox", "alive", "state", "log"):
        assert 권한(base / 이름) == 0o700
    assert 권한(base) == 0o700
    # 임시 파일이 남지 않는다
    assert [p.name for p in note.parent.iterdir()] == [note.name]


async def test_wait_done_결과():
    note = bridge.write_note("cli-a", "prompt", 30, text="가")
    done = note.with_name(note.name + ".done")

    async def 모드():
        await asyncio.sleep(0.1)
        done.write_text(json.dumps({"status": "working"}))
        await asyncio.sleep(0.1)
        done.write_text(json.dumps({"status": "accepted"}))

    일 = asyncio.create_task(모드())
    assert await bridge.wait_done(note, 2) == {"status": "accepted"}
    await 일


async def test_wait_done_시간_넘김():
    note = bridge.write_note("cli-a", "prompt", 30, text="가")
    assert await bridge.wait_done(note, 0.3) is None
    # working 은 아직 끝난 게 아니다
    note.with_name(note.name + ".done").write_text(json.dumps({"status": "working"}))
    assert await bridge.wait_done(note, 0.3) is None


def test_discard_는_둘_다_지운다():
    note = bridge.write_note("cli-a", "stop", 30)
    done = note.with_name(note.name + ".done")
    done.write_text(json.dumps({"status": "stopped"}))
    bridge.discard(note)
    assert not note.exists() and not done.exists()
    bridge.discard(note)  # 없어도 조용히


def test_clear_pending_은_받지_않은_것만(base):
    받은 = bridge.write_note("cli-a", "prompt", 30, text="가")
    받은.with_name(받은.name + ".done").write_text(json.dumps({"status": "accepted"}))
    bridge.write_note("cli-a", "prompt", 30, text="나")
    bridge.write_note("cli-a", "prompt", 30, text="다")
    assert bridge.clear_pending("cli-a") == 2
    assert sorted(p.name for p in (base / "inbox" / "cli-a").glob("*.json")) == [받은.name]
    assert bridge.clear_pending("없는-대화") == 0


def test_alive_는_신선할_때만(base):
    파일 = base / "alive" / "cli-a.json"
    assert bridge.alive("cli-a") is None
    파일.write_text(json.dumps({"at": bridge.now_ms() - 89_000, "busy": True, "since": 1}))
    assert bridge.alive("cli-a")["busy"] is True
    파일.write_text(json.dumps({"at": bridge.now_ms() - 91_000, "busy": True, "since": 1}))
    assert bridge.alive("cli-a") is None
    파일.write_text('{"at": 1')
    assert bridge.alive("cli-a") is None


def test_report_깨진_파일은_None(base):
    파일 = base / "outbox" / "cli-a.json"
    assert bridge.report("cli-a") is None
    파일.write_text('{"at": 1, "recap"')
    assert bridge.report("cli-a") is None
    보고 = {"at": 1, "recap": "끝", "ask": None, "actions": [], "text": "끝났어요", "reason": "end_turn"}
    파일.write_text(json.dumps(보고, ensure_ascii=False))
    assert bridge.report("cli-a") == 보고


def test_읽음_표시_왕복(base):
    assert bridge.last_read("a") == 0
    bridge.mark_read("b", 7)
    bridge.mark_read("a", 5)
    assert bridge.last_read("a") == 5
    assert bridge.last_read("b") == 7
    assert 권한(base / "state" / "read.json") == 0o600


def test_log_sent_는_한_줄씩(base):
    bridge.log_sent("send_prompt", "local_1", "제목", "가")
    bridge.log_sent("stop_session", "local_2", "다른 제목", "")
    파일 = base / "log" / "sent.jsonl"
    줄 = 파일.read_text().splitlines()
    assert len(줄) == 2
    첫 = json.loads(줄[0])
    assert 첫["tool"] == "send_prompt" and 첫["session_id"] == "local_1"
    assert 첫["title"] == "제목" and 첫["text"] == "가" and isinstance(첫["at"], int)
    assert json.loads(줄[1])["tool"] == "stop_session"
    assert 권한(파일) == 0o600


def test_on_파일(base):
    전 = bridge.now_ms()
    bridge.touch_on()
    on = json.loads((base / "on.json").read_text())
    assert on["pid"] == os.getpid() and 전 <= on["at"] <= bridge.now_ms()
    assert 권한(base / "on.json") == 0o600
    bridge.clear_on()
    assert not (base / "on.json").exists()
    bridge.clear_on()  # 없어도 조용히


def test_sweep_inbox_는_오래된_것만(base):
    지난 = time.time() - 660  # 11분 전
    묵은 = bridge.write_note("cli-a", "prompt", 30, text="가")
    묵은_답 = 묵은.with_name(묵은.name + ".done")
    묵은_답.write_text(json.dumps({"status": "submitted"}))
    for path in (묵은, 묵은_답):
        os.utime(path, (지난, 지난))
    새것 = bridge.write_note("cli-a", "prompt", 30, text="나")
    assert bridge.sweep_inbox() == 2
    assert [p.name for p in (base / "inbox" / "cli-a").iterdir()] == [새것.name]
    shutil.rmtree(base / "inbox")
    assert bridge.sweep_inbox() == 0


def test_목록_순서_왕복(base):
    assert bridge.last_list() == []
    bridge.save_list(["local_b", "local_a", "local_c"])
    assert bridge.last_list() == ["local_b", "local_a", "local_c"]
    파일 = base / "state" / "list.json"
    assert 권한(파일) == 0o600
    # 한 시간이 지난 목록은 쓰지 않는다
    파일.write_text(json.dumps({"at": bridge.now_ms() - 61 * 60_000, "ids": ["local_a"]}))
    assert bridge.last_list() == []
    파일.write_text('{"at": 1, "ids"')
    assert bridge.last_list() == []


def test_새_대화_상태_왕복(base):
    assert bridge.new_status() is None
    bridge.set_new_status("opening", "새 일")
    상태 = bridge.new_status()
    assert 상태["status"] == "opening" and 상태["title"] == "새 일"
    assert "error" not in 상태 and isinstance(상태["at"], int)
    bridge.set_new_status("failed", "새 일", "카드가 생기지 않았어요")
    assert bridge.new_status()["error"] == "카드가 생기지 않았어요"
    assert 권한(base / "state" / "new.json") == 0o600
