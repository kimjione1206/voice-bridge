"""대화 기록에서 그림을 찾아 다듬고, 폰에서 열어 볼 수 있게 보관한다. 보관함은 ~/.claude/voice-bridge/pictures."""

import base64
import binascii
import glob
import hashlib
import io
import json
import os
import re
import secrets
import shutil
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path

from PIL import EpsImagePlugin, Image, ImageOps

import bridge

# EPS 를 그리려면 Pillow 가 Ghostscript(gs) 를 실행한다. 기록 속 남의 PostScript 가 이 맥에서 돌지 않게 아예 끈다.
# 그러면 EPS 는 열다가 OSError 가 나 normalize 가 None 을 돌려준다. 다른 형식은 전과 같이 연다
EpsImagePlugin.gs_binary = False

PUBLIC_URL = ""  # 서버가 시작할 때 .env 의 PUBLIC_URL 로 채운다
TRANSCRIPTS_GLOB = os.path.expanduser("~/.claude/projects/*/{cli_id}.jsonl")
MAX_COUNT = 3
MAX_EDGE = 1280  # 다듬은 그림의 긴 변(픽셀)
JPEG_QUALITY = 80
MAX_FILE_BYTES = 20 * 1024 * 1024  # 이보다 큰 그림 파일은 읽지 않는다
SCAN_LIMIT_BYTES = 64 * 1024 * 1024  # 기록의 끝에서 여기까지만 본다
KEEP_S = 7 * 86_400
SUFFIXES = (".png", ".jpg", ".jpeg", ".webp", ".gif")
_CHUNK = 1024 * 1024  # 기록을 끝에서부터 읽는 덩어리 크기
_CLI_ID = re.compile(r"[0-9A-Za-z-]{1,64}")
_BATCH = re.compile(r"[0-9a-f]{8}")
_EPOCH = datetime(1970, 1, 1, tzinfo=timezone.utc)


@dataclass(frozen=True)
class Picture:
    data: bytes  # 다듬은 JPEG
    at: int | None  # 기록에 남은 시각(ms). 모르면 None
    caption: str  # 그 대화가 붙인 설명. 없으면 ""


def _box() -> Path:
    """보관함. 시험이 bridge.BASE 를 바꿔 끼우므로 부를 때마다 계산한다."""
    return bridge.BASE / "pictures"


def transcript_path(cli_id: str) -> Path | None:
    """그 대화의 기록 파일. 번호 모양이 다르거나 없으면 None, 여럿이면 가장 최근에 고쳐진 것."""
    if not isinstance(cli_id, str) or not _CLI_ID.fullmatch(cli_id):  # 글자를 그대로 glob 에 넣지 않게
        return None
    found = []
    for path in glob.glob(TRANSCRIPTS_GLOB.format(cli_id=cli_id)):
        try:
            found.append((os.stat(path).st_mtime, path))
        except OSError:
            continue
    return Path(max(found)[1]) if found else None


def normalize(raw: bytes) -> bytes | None:
    """그림을 JPEG 로 다듬는다: 방향 바로잡기, 투명한 곳은 흰 바탕, 긴 변이 MAX_EDGE 를 넘을 때만 줄이기.
    움직이는 그림은 첫 장면만. 그림이 아니거나 여는 중에 무슨 일이 나면 None."""
    try:
        with Image.open(io.BytesIO(raw)) as img:
            img = ImageOps.exif_transpose(img)  # 첫 장면의 사본
            rgba = img.convert("RGBA")
            back = Image.new("RGBA", rgba.size, (255, 255, 255, 255))
            back.alpha_composite(rgba)
            out = back.convert("RGB")
            if max(out.size) > MAX_EDGE:
                out.thumbnail((MAX_EDGE, MAX_EDGE))
            buf = io.BytesIO()
            out.save(buf, "JPEG", quality=JPEG_QUALITY)
            return buf.getvalue()
    except Exception:
        return None


def _lines_backward(path: Path) -> Iterator[bytes]:
    """기록의 줄을 끝에서부터 하나씩 돌려준다. 파일을 통째로 읽지 않고, 끝에서 SCAN_LIMIT_BYTES 를 넘으면 그친다."""
    with path.open("rb") as f:
        end = f.seek(0, os.SEEK_END)
        stop = max(0, end - SCAN_LIMIT_BYTES)
        pos, tail = end, b""
        while pos > stop:
            size = min(_CHUNK, pos - stop)
            pos -= size
            f.seek(pos)
            parts = (f.read(size) + tail).split(b"\n")
            tail = parts[0]  # 앞부분이 아직 덜 읽혔을 수 있는 줄
            yield from reversed(parts[1:])
        if stop == 0:  # 한도에 잘린 줄은 버린다
            yield tail


def _ms(timestamp) -> int | None:
    """"2026-11-29T18:03:59.540Z" 같은 시각을 ms 로. 못 읽으면 None."""
    try:
        at = datetime.fromisoformat(timestamp)
        return (at - _EPOCH) // timedelta(milliseconds=1)
    except (TypeError, ValueError):
        return None


def _tool_result_images(block: dict) -> Iterator[tuple[bytes, str]]:
    """도구 결과 블록 속 base64 그림. 뒤의 것이 먼저."""
    if block.get("type") != "tool_result" or not isinstance(block.get("content"), list):
        return
    for item in reversed(block["content"]):
        if not isinstance(item, dict) or item.get("type") != "image":
            continue
        source = item.get("source")
        if not isinstance(source, dict) or source.get("type") != "base64" or not isinstance(source.get("data"), str):
            continue
        try:
            yield base64.b64decode(source["data"], validate=True), ""
        except (binascii.Error, ValueError):
            continue


def _sent_files(block: dict, cwd: str) -> Iterator[tuple[bytes, str]]:
    """SendUserFile 로 보낸 그림 파일. 뒤의 파일이 먼저. 쓸 차례가 왔을 때만 읽는다."""
    if block.get("type") != "tool_use" or block.get("name") != "SendUserFile":
        return
    args = block.get("input")
    if not isinstance(args, dict) or not isinstance(args.get("files"), list):
        return
    caption = args.get("caption") if isinstance(args.get("caption"), str) else ""
    for name in reversed(args["files"]):
        if not isinstance(name, str) or not name.lower().endswith(SUFFIXES):
            continue
        path = Path(cwd) / name  # 절대 경로면 cwd 는 무시된다
        try:
            if not path.is_file() or path.stat().st_size > MAX_FILE_BYTES:
                continue
            yield path.read_bytes(), caption
        except OSError:
            continue


def _candidates(line: bytes, cwd: str) -> Iterator[tuple[bytes, int | None, str]]:
    """한 줄에서 나온 그림(원본 바이트, 시각, 설명). 보지 않는 줄이면 아무것도 없다."""
    if b"image" not in line and b"SendUserFile" not in line:  # 그림이 있을 수 없는 줄은 풀지 않는다
        return
    try:
        entry = json.loads(line)
    except ValueError:
        return
    if not isinstance(entry, dict) or entry.get("isSidechain"):
        return
    kind = entry.get("type")
    message = entry.get("message")
    content = message.get("content") if isinstance(message, dict) else None
    if kind not in ("user", "assistant") or not isinstance(content, list):
        return
    at = _ms(entry.get("timestamp"))
    for block in reversed(content):
        if not isinstance(block, dict):
            continue
        found = _tool_result_images(block) if kind == "user" else _sent_files(block, cwd)
        for raw, caption in found:
            yield raw, at, caption


def latest(transcript: Path, count: int, cwd: str) -> list[Picture]:
    """기록에 가장 최근에 남은 그림 count 장(모자라면 있는 만큼). 가장 최근 것이 먼저."""
    found: list[Picture] = []
    seen: set[bytes] = set()
    for line in _lines_backward(transcript):
        for raw, at, caption in _candidates(line, cwd):
            digest = hashlib.sha256(raw).digest()
            if digest in seen:
                continue
            seen.add(digest)
            data = normalize(raw)
            if data is None:
                continue
            found.append(Picture(data, at, caption))
            if len(found) >= count:
                return found
    return found


def save(pictures: list[Picture], title: str, session_id: str) -> str:
    """그림 묶음을 보관함에 넣고 묶음 번호(8자리)를 돌려준다. meta.json 은 마지막에 써서 다 쓴 묶음만 보이게 한다."""
    box = _box()
    box.mkdir(mode=0o700, parents=True, exist_ok=True)
    while True:
        batch = secrets.token_hex(4)
        folder = box / batch
        try:
            folder.mkdir(mode=0o700)
            break
        except FileExistsError:  # 이미 있는 번호면 다시 뽑는다
            continue
    os.chmod(folder, 0o700)
    for n, picture in enumerate(pictures, start=1):
        fd = os.open(folder / f"{n}.jpg", os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "wb") as f:
            f.write(picture.data)
    bridge._write_json(folder / "meta.json", {
        "at": bridge.now_ms(),
        "title": title,
        "session_id": session_id,
        "pictures": [{"at": p.at, "caption": p.caption} for p in pictures],
    })
    return batch


def link(batch: str) -> str:
    """사용자가 폰에서 눌러 볼 주소."""
    return f"{PUBLIC_URL}/p/{batch}"


def load_meta(batch: str) -> dict | None:
    """묶음의 meta.json. 번호 모양이 다르거나, 없거나, 깨졌으면 None."""
    if not isinstance(batch, str) or not _BATCH.fullmatch(batch):
        return None
    meta = bridge._read_json(_box() / batch / "meta.json")
    if meta is None or not isinstance(meta.get("pictures"), list):
        return None
    return meta


def picture_file(batch: str, n: int) -> Path | None:
    """묶음의 n 번째 그림 파일. 번호 모양이 다르거나, n 이 그림 수 밖이거나, 파일이 없으면 None."""
    meta = load_meta(batch)
    if meta is None or not 1 <= n <= len(meta["pictures"]):
        return None
    path = _box() / batch / f"{n}.jpg"
    return path if path.is_file() else None


def sweep(max_age_s: int = KEEP_S) -> int:
    """max_age_s 보다 오래된 묶음을 폴더째 지우고 지운 수를 돌려준다.
    meta.json 이 없거나 깨진 묶음은 폴더가 마지막으로 고쳐진 때로 본다. 보관함이 없으면 0."""
    box = _box()
    if not box.is_dir():
        return 0
    cutoff = bridge.now_ms() - max_age_s * 1000
    count = 0
    for folder in box.iterdir():
        try:
            if not folder.is_dir():
                continue
            at = (bridge._read_json(folder / "meta.json") or {}).get("at")
            if not isinstance(at, (int, float)):
                at = folder.stat().st_mtime * 1000
            if at < cutoff:
                shutil.rmtree(folder)
                count += 1
        except FileNotFoundError:  # 그 사이 지워진 묶음
            continue
    return count
