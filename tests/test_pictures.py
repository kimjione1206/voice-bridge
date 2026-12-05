import base64
import builtins
import io
import json
import os
import socket
import stat
import subprocess
import time
from datetime import datetime, timezone
from pathlib import Path

import pytest
from PIL import Image

import bridge
import pictures
import server

빨강, 초록, 파랑, 노랑 = (255, 0, 0), (0, 160, 0), (0, 0, 255), (255, 220, 0)


@pytest.fixture(autouse=True)
def 자리(tmp_path, monkeypatch):
    # 진짜 ~/.claude 는 건드리지 않는다
    monkeypatch.setattr(bridge, "BASE", tmp_path / "voice-bridge")
    monkeypatch.setattr(pictures, "TRANSCRIPTS_GLOB", str(tmp_path / "projects" / "*" / "{cli_id}.jsonl"))
    bridge.ensure_dirs()


def 그림(색, 크기=(40, 30), 형식="PNG", 모드="RGB"):
    buf = io.BytesIO()
    Image.new(모드, 크기, 색).save(buf, 형식)
    return buf.getvalue()


def 색(data):
    """다듬은 그림의 가운데 점 색이 어느 색에 가장 가까운지."""
    with Image.open(io.BytesIO(data)) as img:
        assert img.format == "JPEG"
        점 = img.convert("RGB").getpixel((img.width // 2, img.height // 2))
    후보 = {"빨강": 빨강, "초록": 초록, "파랑": 파랑, "노랑": 노랑, "흰색": (255, 255, 255)}
    return min(후보, key=lambda k: sum((a - b) ** 2 for a, b in zip(후보[k], 점)))


def 시각(초):
    return datetime.fromtimestamp(초, timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.") + "540Z"


def 밀리초(초):
    return 초 * 1000 + 540


def 결과_줄(*그림들, 초=1_790_000_000, **더):
    블록들 = [{"type": "image", "source": {"type": "base64", "media_type": "image/png",
                                         "data": base64.b64encode(g).decode()}} for g in 그림들]
    return {"type": "user", "timestamp": 시각(초), "isSidechain": False,
            "message": {"role": "user", "content": [
                {"type": "tool_result", "tool_use_id": "t1", "content": 블록들}]}, **더}


def 보낸_줄(files, caption="설명", 초=1_790_000_000):
    return {"type": "assistant", "timestamp": 시각(초), "message": {"role": "assistant", "content": [
        {"type": "text", "text": "보낼게요"},
        {"type": "tool_use", "id": "u1", "name": "SendUserFile", "input": {"files": files, "caption": caption}}]}}


def 기록(tmp_path, *줄들, cli_id="cli-a"):
    path = tmp_path / "projects" / "-Users-x" / f"{cli_id}.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as f:
        for 줄 in 줄들:
            f.write((줄 if isinstance(줄, str) else json.dumps(줄, ensure_ascii=False)) + "\n")
    return path


def test_가장_최근_그림부터(tmp_path):
    path = 기록(tmp_path, 결과_줄(그림(빨강), 초=100), 결과_줄(그림(초록), 초=200), 결과_줄(그림(파랑), 초=300))
    found = pictures.latest(path, 2, "/")
    assert [색(p.data) for p in found] == ["파랑", "초록"]
    assert [p.at for p in found] == [밀리초(300), 밀리초(200)]
    assert [p.caption for p in found] == ["", ""]
    # 모자라면 있는 만큼
    assert [색(p.data) for p in pictures.latest(path, 5, "/")] == ["파랑", "초록", "빨강"]


def test_시각을_못_읽으면_None(tmp_path):
    줄 = 결과_줄(그림(빨강))
    줄["timestamp"] = "어제"
    없음 = 결과_줄(그림(초록))
    del 없음["timestamp"]
    found = pictures.latest(기록(tmp_path, 줄, 없음), 2, "/")
    assert [p.at for p in found] == [None, None]


def test_한_결과에_여럿이면_뒤의_것이_먼저(tmp_path):
    path = 기록(tmp_path, 결과_줄(그림(빨강), 그림(초록)))
    assert [색(p.data) for p in pictures.latest(path, 3, "/")] == ["초록", "빨강"]


def test_보낸_파일도_그림(tmp_path):
    작업 = tmp_path / "작업"
    작업.mkdir()
    (작업 / "a.png").write_bytes(그림(빨강))
    (작업 / "sub").mkdir()
    (작업 / "sub" / "b.JPG").write_bytes(그림(초록, 형식="JPEG"))
    path = 기록(tmp_path,
               결과_줄(그림(노랑), 초=100),
               보낸_줄([str(작업 / "a.png"), "sub/b.JPG"], caption="게임 화면", 초=200))
    found = pictures.latest(path, 3, str(작업))
    # 한 호출 안에서는 뒤의 파일이 먼저, 상대 경로는 cwd 에 붙인다
    assert [색(p.data) for p in found] == ["초록", "빨강", "노랑"]
    assert [p.caption for p in found] == ["게임 화면", "게임 화면", ""]
    assert found[0].at == 밀리초(200)
    # caption 이 글이 아니면 ""
    path = 기록(tmp_path, 보낸_줄([str(작업 / "a.png")], caption=None))
    assert [p.caption for p in pictures.latest(path, 1, "/")] == [""]


def test_보낸_파일_가운데_건너뛰는_것(tmp_path, monkeypatch):
    작업 = tmp_path / "작업"
    작업.mkdir()
    (작업 / "그림.bmp").write_bytes(그림(빨강, 형식="BMP"))
    (작업 / "글.png").write_text("그림이 아니에요")
    큰 = io.BytesIO()
    Image.frombytes("RGB", (100, 100), os.urandom(30_000)).save(큰, "PNG")  # 잡음이라 줄지 않는다
    (작업 / "큰.png").write_bytes(큰.getvalue())
    (작업 / "좋은.png").write_bytes(그림(초록))
    (작업 / "폴더.png").mkdir()
    monkeypatch.setattr(pictures, "MAX_FILE_BYTES", 1000)
    assert len(그림(초록)) <= 1000 < (작업 / "큰.png").stat().st_size
    files = ["좋은.png", str(작업 / "큰.png"), "글.png", "없는.png", "그림.bmp", "폴더.png", 3]
    found = pictures.latest(기록(tmp_path, 보낸_줄(files)), 3, str(작업))
    assert [색(p.data) for p in found] == ["초록"]


def test_보지_않는_줄(tmp_path):
    곁가지 = 결과_줄(그림(빨강), isSidechain=True)
    사본 = {"type": "api-request-blob", "message": 결과_줄(그림(파랑))["message"]}
    글_결과 = {"type": "user", "message": {"content": [{"type": "tool_result", "content": "그림 없음"}]}}
    글_내용 = {"type": "user", "message": {"content": "그냥 글"}}
    엉뚱한_모양 = {"type": "user", "message": {"content": [{"type": "tool_result", "content": [
        {"type": "image", "source": {"type": "url", "url": "https://x"}},
        {"type": "image", "source": {"type": "base64", "data": "!!!"}},
        "글", 3]}]}}
    path = 기록(tmp_path, 곁가지, 사본, "JSON 이 아님 image SendUserFile", 글_결과, 글_내용, 엉뚱한_모양, "[1, 2]")
    assert pictures.latest(path, 3, "/") == []
    # 진짜 것이 섞여 있으면 그것만
    path = 기록(tmp_path, 결과_줄(그림(초록)), 곁가지, 사본, 글_결과, 엉뚱한_모양)
    assert [색(p.data) for p in pictures.latest(path, 3, "/")] == ["초록"]


def test_같은_그림은_한_번만(tmp_path):
    같은 = 그림(빨강)
    path = 기록(tmp_path, 결과_줄(그림(초록)), 결과_줄(같은), 결과_줄(같은, 같은))
    assert [색(p.data) for p in pictures.latest(path, 3, "/")] == ["빨강", "초록"]


def test_끝에서부터_읽고_한도에서_그친다(tmp_path, monkeypatch):
    오래된 = json.dumps(결과_줄(그림(빨강), 초=100))
    채움 = json.dumps({"type": "user", "message": {"content": "가" * 5000}}, ensure_ascii=False)
    새것 = json.dumps(결과_줄(그림(초록), 초=200))
    path = 기록(tmp_path, 오래된, 채움, 새것)
    assert len(pictures.latest(path, 3, "/")) == 2
    monkeypatch.setattr(pictures, "SCAN_LIMIT_BYTES", len(새것.encode()) + len(채움.encode()) + 10)
    found = pictures.latest(path, 3, "/")
    assert [색(p.data) for p in found] == ["초록"]
    # 덩어리 경계에 걸린 긴 줄도 온전히 읽는다
    monkeypatch.setattr(pictures, "_CHUNK", 7)
    assert [색(p.data) for p in pictures.latest(path, 3, "/")] == ["초록"]
    monkeypatch.setattr(pictures, "SCAN_LIMIT_BYTES", 10**9)
    assert [색(p.data) for p in pictures.latest(path, 3, "/")] == ["초록", "빨강"]


def test_큰_그림은_줄인다():
    큰 = pictures.normalize(그림(파랑, 크기=(3000, 2000)))
    with Image.open(io.BytesIO(큰)) as img:
        assert img.format == "JPEG" and img.size == (1280, 853)
    작은 = pictures.normalize(그림(파랑, 크기=(200, 100)))
    with Image.open(io.BytesIO(작은)) as img:
        assert img.format == "JPEG" and img.size == (200, 100)


def test_투명한_그림과_움직이는_그림():
    투명 = pictures.normalize(그림((255, 0, 0, 0), 모드="RGBA"))
    with Image.open(io.BytesIO(투명)) as img:
        assert img.mode == "RGB"
    assert 색(투명) == "흰색"  # 투명한 곳은 흰 바탕
    buf = io.BytesIO()
    장면 = [Image.new("RGB", (20, 20), 빨강), Image.new("RGB", (20, 20), 파랑)]
    장면[0].save(buf, "GIF", save_all=True, append_images=장면[1:], duration=100)
    움직임 = pictures.normalize(buf.getvalue())
    with Image.open(io.BytesIO(움직임)) as img:
        assert img.mode == "RGB"
    assert 색(움직임) == "빨강"  # 첫 장면만


def test_그림이_아니면_None():
    assert pictures.normalize(b"") is None
    assert pictures.normalize("그림 아님".encode()) is None
    assert pictures.normalize(그림(빨강)[:60]) is None  # 잘린 그림


def test_EPS_는_Ghostscript_로_그리지_않는다(monkeypatch):
    # 기록 속 남의 PostScript 를 그림인 척 받아도 gs 를 부르지 않고 None. 프로그램 실행·접속·바깥 파일 열기가 한 번도 없어야 한다
    eps = (b"%!PS-Adobe-3.0 EPSF-3.0\n%%BoundingBox: 0 0 10 10\n"
           b"newpath 0 0 moveto 10 10 lineto stroke\n%%EOF\n")
    with Image.open(io.BytesIO(eps)) as img:
        assert img.format == "EPS"  # 막지 않으면 Pillow 가 gs 로 그리려 드는 입력
    assert 색(pictures.normalize(그림(빨강, 형식="BMP"))) == "빨강"  # 다른 형식은 전처럼 연다
    불린 = []

    def 막기(이름):
        def 가짜(*args, **kwargs):
            불린.append(이름)
            raise OSError(f"시험에서 막은 {이름}")
        return 가짜

    for 모듈, 이름 in [(subprocess, "Popen"), (subprocess, "check_call"), (subprocess, "run"), (os, "system"),
                     (os, "posix_spawn"), (os, "posix_spawnp"), (os, "fork"),
                     (socket.socket, "connect"), (socket, "create_connection"), (socket, "getaddrinfo")]:
        monkeypatch.setattr(모듈, 이름, 막기(이름))
    안 = Path(pictures.__file__).resolve().parent

    def 파일_막기(이름, 진짜):
        def 가짜(file, *args, **kwargs):
            if not isinstance(file, int) and (str(file).startswith("file:")
                                              or not Path(os.fsdecode(file)).resolve().is_relative_to(안)):
                불린.append(f"{이름}({file})")
                raise OSError(f"시험에서 막은 {이름}")
            return 진짜(file, *args, **kwargs)
        return 가짜

    monkeypatch.setattr(builtins, "open", 파일_막기("open", builtins.open))
    monkeypatch.setattr(io, "open", 파일_막기("io.open", io.open))
    monkeypatch.setattr(os, "open", 파일_막기("os.open", os.open))
    assert pictures.normalize(eps) is None
    assert 불린 == []


def test_transcript_path(tmp_path):
    assert pictures.transcript_path("cli-a") is None
    옛것 = 기록(tmp_path, 결과_줄(그림(빨강)))
    os.utime(옛것, (time.time() - 100, time.time() - 100))
    새것 = tmp_path / "projects" / "-Users-y" / "cli-a.jsonl"
    새것.parent.mkdir(parents=True)
    새것.write_text("")
    assert pictures.transcript_path("cli-a") == 새것
    assert pictures.transcript_path("cli-b") is None
    # 모양이 다른 번호는 glob 에 넣지 않는다
    (tmp_path / "projects" / "-Users-x" / "a*.jsonl").write_text("")
    for 이상한 in ("../x", "a*", "*", "", "cli-a\n", "a" * 65):
        assert pictures.transcript_path(이상한) is None


def 권한(path):
    return stat.S_IMODE(path.stat().st_mode)


def test_보관과_꺼내기():
    found = [pictures.Picture(그림(빨강, 형식="JPEG"), 1000, "첫째"), pictures.Picture(그림(초록, 형식="JPEG"), None, "")]
    batch = pictures.save(found, "격투 게임", "local_x")
    assert len(batch) == 8 and set(batch) <= set("0123456789abcdef")
    folder = bridge.BASE / "pictures" / batch
    assert 권한(folder) == 0o700
    assert {p.name: 권한(p) for p in folder.iterdir()} == {"1.jpg": 0o600, "2.jpg": 0o600, "meta.json": 0o600}
    meta = pictures.load_meta(batch)
    assert meta["title"] == "격투 게임" and meta["session_id"] == "local_x"
    assert abs(meta["at"] - bridge.now_ms()) < 5000
    assert meta["pictures"] == [{"at": 1000, "caption": "첫째"}, {"at": None, "caption": ""}]
    assert pictures.picture_file(batch, 1).read_bytes() == found[0].data
    assert pictures.picture_file(batch, 2).read_bytes() == found[1].data


def test_번호가_겹치면_다시_뽑는다(monkeypatch):
    뽑힐_것 = iter(["0a1b2c3d", "0a1b2c3d", "11112222"])
    monkeypatch.setattr(pictures.secrets, "token_hex", lambda n: next(뽑힐_것))
    found = [pictures.Picture(그림(빨강, 형식="JPEG"), None, "")]
    assert pictures.save(found, "가", "local_x") == "0a1b2c3d"
    assert pictures.save(found, "나", "local_y") == "11112222"
    assert pictures.load_meta("0a1b2c3d")["title"] == "가"


def test_꺼낼_수_없는_것():
    batch = pictures.save([pictures.Picture(그림(빨강, 형식="JPEG"), None, "")], "가", "local_x")
    for 번호 in ("../x", "ABCDEF12", "0a1b2c3", "0a1b2c3d", batch + "\n", ""):
        assert pictures.load_meta(번호) is None
        assert pictures.picture_file(번호, 1) is None
    assert pictures.picture_file(batch, 0) is None
    assert pictures.picture_file(batch, 2) is None
    assert pictures.picture_file(batch, 1) is not None
    # 깨진 meta 는 없는 것과 같다
    (bridge.BASE / "pictures" / batch / "meta.json").write_text("{깨짐")
    assert pictures.load_meta(batch) is None and pictures.picture_file(batch, 1) is None
    # 파일이 없으면 None
    batch = pictures.save([pictures.Picture(그림(빨강, 형식="JPEG"), None, "")], "가", "local_x")
    (bridge.BASE / "pictures" / batch / "1.jpg").unlink()
    assert pictures.picture_file(batch, 1) is None


def 묵은_묶음(일):
    batch = pictures.save([pictures.Picture(그림(빨강, 형식="JPEG"), None, "")], "가", "local_x")
    meta_path = bridge.BASE / "pictures" / batch / "meta.json"
    meta = json.loads(meta_path.read_text())
    meta["at"] -= 일 * 86_400_000
    meta_path.write_text(json.dumps(meta))
    return batch


def test_sweep_은_오래된_묶음만(tmp_path, monkeypatch):
    오래된 = 묵은_묶음(8)
    방금 = 묵은_묶음(0)
    meta_없는_옛_폴더 = bridge.BASE / "pictures" / "deadbeef"
    meta_없는_옛_폴더.mkdir()
    (meta_없는_옛_폴더 / "1.jpg").write_bytes(b"x")
    지난 = time.time() - 8 * 86_400
    os.utime(meta_없는_옛_폴더, (지난, 지난))
    meta_없는_새_폴더 = bridge.BASE / "pictures" / "cafebabe"
    meta_없는_새_폴더.mkdir()
    assert pictures.sweep() == 2
    assert sorted(p.name for p in (bridge.BASE / "pictures").iterdir()) == sorted([방금, "cafebabe"])
    assert pictures.load_meta(오래된) is None
    # 보관함이 없으면 0
    monkeypatch.setattr(bridge, "BASE", tmp_path / "없음")
    assert pictures.sweep() == 0


def test_주소(monkeypatch):
    # 넣어 준 공개 주소를 쓴다(서버가 시작할 때 .env 의 PUBLIC_URL 을 넣는다)
    monkeypatch.setattr(pictures, "PUBLIC_URL", "https://bridge.example.com")
    assert pictures.link("0a1b2c3d") == "https://bridge.example.com/p/0a1b2c3d"
    monkeypatch.setattr(pictures, "PUBLIC_URL", "https://voice.example.org")
    assert pictures.link("0a1b2c3d") == "https://voice.example.org/p/0a1b2c3d"
    assert 'pictures.PUBLIC_URL = env["PUBLIC_URL"]' in Path(server.__file__).read_text(encoding="utf-8")
