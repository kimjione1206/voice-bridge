"""그림 보는 웹 화면. 깃허브로 로그인한 주인만 본다.
로그인 상태는 서버에 두지 않는다. 표(cc_view)와 로그인 요청(state)은 서명으로만 확인한다."""

import base64
import hashlib
import hmac
import html
import json
import re
import secrets
import time
from urllib.parse import urlencode

import httpx2
from fastmcp import FastMCP
from starlette.middleware import Middleware
from starlette.requests import Request
from starlette.responses import HTMLResponse, RedirectResponse, Response

import pictures

SESSION_COOKIE = "cc_view"
STATE_COOKIE = "cc_state"
SESSION_S = 30 * 86_400
STATE_S = 600
CALLBACK_PATH = "/auth/callback"  # 깃허브 앱에 등록한 콜백 그대로. 깃허브는 등록한 주소와 글자까지 같은 주소만 받는다
STATE_PREFIX = "view."  # 그림 화면이 보낸 로그인 요청의 표시. 커넥터 로그인의 state(secrets.token_urlsafe)에는 점이 없다
AUTHORIZE_URL = "https://github.com/login/oauth/authorize"
TOKEN_URL = "https://github.com/login/oauth/access_token"
USER_URL = "https://api.github.com/user"

BAD_REQUEST = "로그인 요청이 맞지 않거나 시간이 지났어요. 그림 주소를 다시 눌러 주세요."
NOT_OWNER = "이 계정으로는 볼 수 없어요."
NEED_LOGIN = "로그인이 필요해요."
NOT_FOUND = "그림을 찾지 못했어요. 그림은 일주일 뒤에 지워져요."
GITHUB_FAILED = "깃허브에 확인하지 못했어요. 그림 주소를 다시 눌러 주세요."

_BATCH = re.compile(r"[0-9a-f]{8}")
_NEXT = re.compile(r"/p/[0-9a-f]{8}")
_HEADERS = {
    "Cache-Control": "private, no-store",
    "Referrer-Policy": "no-referrer",
    "X-Robots-Tag": "noindex",
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
}
_CSP = "default-src 'none'; img-src 'self'; style-src 'unsafe-inline'; frame-ancestors 'none'"
_COOKIE = {"secure": True, "httponly": True, "samesite": "lax"}


# ── 서명 ──────────────────────────────────────────────


def signing_key(jwt_signing_key: str) -> bytes:
    """.env 의 서명 열쇠를 그대로 쓰지 않고 그림 화면용 열쇠를 따로 뽑는다."""
    return hmac.new(jwt_signing_key.encode(), b"voice-bridge viewer v1", hashlib.sha256).digest()


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def _mac(body: str, key: bytes) -> str:
    return _b64(hmac.new(key, body.encode(), hashlib.sha256).digest())


def sign(payload: dict, key: bytes) -> str:
    """<payload JSON 의 base64url>.<HMAC-SHA256 의 base64url>"""
    body = _b64(json.dumps(payload, separators=(",", ":")).encode())
    return f"{body}.{_mac(body, key)}"


def unsign(token: str | None, key: bytes) -> dict | None:
    """서명이 맞고 exp(초)가 지나지 않은 payload. 모양·서명·exp 가운데 하나라도 틀리면 None."""
    if not isinstance(token, str) or token.count(".") != 1:
        return None
    body, mac = token.split(".")
    if not hmac.compare_digest(mac.encode(), _mac(body, key).encode()):
        return None
    try:
        payload = json.loads(base64.urlsafe_b64decode(body + "=" * (-len(body) % 4)))
    except ValueError:
        return None
    if not isinstance(payload, dict):
        return None
    exp = payload.get("exp")
    if isinstance(exp, bool) or not isinstance(exp, (int, float)) or exp <= time.time():
        return None
    return payload


# ── 깃허브 ─────────────────────────────────────────────


async def github_user_id(code: str, client_id: str, client_secret: str, redirect_uri: str) -> str | None:
    """깃허브가 돌려준 code 로 토큰을 받아 계정의 숫자 번호를 글자로 읽는다. 어디서든 실패하면 None.
    토큰은 이 함수 밖으로 내보내지 않고, 비밀 값·토큰·코드를 찍지 않는다."""
    try:
        async with httpx2.AsyncClient(timeout=10) as client:
            r = await client.post(
                TOKEN_URL,
                data={"client_id": client_id, "client_secret": client_secret, "code": code, "redirect_uri": redirect_uri},
                headers={"Accept": "application/json"},
            )
            token = r.json().get("access_token") if r.status_code == 200 else None
            if not isinstance(token, str) or not token:
                return None
            r = await client.get(USER_URL, headers={
                "Authorization": f"Bearer {token}",
                "Accept": "application/vnd.github+json",
                "User-Agent": "voice-bridge",
            })
            user_id = r.json().get("id") if r.status_code == 200 else None
            return str(user_id) if isinstance(user_id, int) and not isinstance(user_id, bool) else None
    except Exception:
        return None


# ── 응답 ──────────────────────────────────────────────


def _page(title: str, body: str, status: int = 200) -> HTMLResponse:
    """바깥 자원이 없는 한국어 HTML 화면. title 과 body 는 이미 escape 한 것."""
    doc = (
        '<!doctype html><html lang="ko"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width, initial-scale=1">'
        f"<title>{title}</title>"
        "<style>body{font-family:sans-serif;margin:16px;line-height:1.5}"
        "img{max-width: 100%;height:auto;display:block}figure{margin:0 0 24px}</style>"
        f"</head><body>{body}</body></html>"
    )
    return HTMLResponse(doc, status_code=status, headers={**_HEADERS, "Content-Security-Policy": _CSP})


def _message(status: int, text: str) -> HTMLResponse:
    escaped = html.escape(text)
    return _page(escaped, f"<p>{escaped}</p>", status)


def _redirect(url: str) -> RedirectResponse:
    return RedirectResponse(url, status_code=302, headers=_HEADERS)


def _gallery(batch: str, meta: dict) -> HTMLResponse:
    title = html.escape(f"{meta.get('title', '')} 그림")
    parts = [f"<h1>{title}</h1>"]
    for n, info in enumerate(meta["pictures"], start=1):
        caption = info.get("caption") if isinstance(info, dict) else None
        figure = f'<figure><img src="/p/{batch}/{n}" alt="그림 {n}">'
        if isinstance(caption, str) and caption:
            figure += f"<figcaption>{html.escape(caption)}</figcaption>"
        parts.append(figure + "</figure>")
    return _page(title, "".join(parts))


def _logged_in(request: Request, key: bytes, is_owner) -> bool:
    payload = unsign(request.cookies.get(SESSION_COOKIE), key)
    return payload is not None and is_owner({"sub": payload.get("sub")})


# ── 길 ───────────────────────────────────────────────


def register(mcp: FastMCP, env: dict[str, str], base_url: str, is_owner) -> None:
    """그림 화면의 길 둘(/p/{batch}, /p/{batch}/{n})을 건다. 이 길은 MCP 로그인 잠금 밖이라 표를 스스로 확인한다."""
    key = signing_key(env["JWT_SIGNING_KEY"])
    client_id = env["GITHUB_CLIENT_ID"]
    redirect_uri = base_url + CALLBACK_PATH

    @mcp.custom_route("/p/{batch}", methods=["GET"])
    async def batch_page(request: Request) -> Response:
        batch = request.path_params["batch"]
        if not _BATCH.fullmatch(batch):
            return _message(404, NOT_FOUND)
        if not _logged_in(request, key, is_owner):
            # 묶음이 있는지 보기 전에 깃허브로 보낸다(있고 없고가 바깥에 드러나지 않게)
            nonce = secrets.token_urlsafe(16)
            state = STATE_PREFIX + sign({"n": nonce, "next": f"/p/{batch}", "exp": int(time.time()) + STATE_S}, key)
            query = urlencode({"client_id": client_id, "redirect_uri": redirect_uri, "state": state})
            response = _redirect(f"{AUTHORIZE_URL}?{query}")
            response.set_cookie(STATE_COOKIE, nonce, max_age=STATE_S, path=CALLBACK_PATH, **_COOKIE)
            return response
        meta = pictures.load_meta(batch)
        if meta is None:
            return _message(404, NOT_FOUND)
        return _gallery(batch, meta)

    @mcp.custom_route("/p/{batch}/{n}", methods=["GET"])
    async def picture(request: Request) -> Response:
        if not _logged_in(request, key, is_owner):
            return _message(403, NEED_LOGIN)
        n = request.path_params["n"]
        path = pictures.picture_file(request.path_params["batch"], int(n)) if re.fullmatch(r"[0-9]{1,3}", n) else None
        try:
            data = path.read_bytes() if path is not None else None
        except OSError:  # 그 사이 청소된 그림
            data = None
        if data is None:
            return _message(404, NOT_FOUND)
        return Response(data, media_type="image/jpeg", headers=_HEADERS)


async def _callback(request: Request, key: bytes, client_id: str, client_secret: str, redirect_uri: str,
                    is_owner) -> Response:
    """그림 화면이 보낸 로그인 요청이 깃허브에서 돌아왔을 때. 요청이 맞는지 먼저 보고, 맞을 때만 깃허브에 묻는다."""
    code = request.query_params.get("code")
    state = request.query_params.get("state", "")
    payload = unsign(state.removeprefix(STATE_PREFIX), key) if code else None
    nonce = request.cookies.get(STATE_COOKIE)
    n = (payload or {}).get("n")
    next_ = (payload or {}).get("next")
    if (not isinstance(n, str) or not isinstance(nonce, str)
            or not hmac.compare_digest(n.encode(), nonce.encode())
            or not isinstance(next_, str) or not _NEXT.fullmatch(next_)):
        return _message(400, BAD_REQUEST)
    user_id = await github_user_id(code, client_id, client_secret, redirect_uri)
    if user_id is None:
        return _message(502, GITHUB_FAILED)
    if not is_owner({"sub": user_id}):
        return _message(403, NOT_OWNER)
    response = _redirect(next_)
    response.set_cookie(SESSION_COOKIE, sign({"sub": user_id, "exp": int(time.time()) + SESSION_S}, key),
                        max_age=SESSION_S, path="/p", **_COOKIE)
    response.delete_cookie(STATE_COOKIE, path=CALLBACK_PATH, **_COOKIE)
    return response


class CallbackSplit:
    """앱 앞에 서서, GET /auth/callback 가운데 state 가 STATE_PREFIX 로 시작하는 것만 가로채 그림 쪽 돌아오기로 답한다.
    나머지는 손대지 않고 안쪽 앱(커넥터 로그인 등)에 그대로 넘긴다."""

    def __init__(self, app, *, key: bytes, client_id: str, client_secret: str, redirect_uri: str, is_owner):
        self.app = app
        self.key = key
        self.client_id = client_id
        self.client_secret = client_secret
        self.redirect_uri = redirect_uri
        self.is_owner = is_owner

    async def __call__(self, scope, receive, send):
        if scope["type"] == "http" and scope["method"] == "GET" and scope["path"] == CALLBACK_PATH:
            request = Request(scope, receive)
            if request.query_params.get("state", "").startswith(STATE_PREFIX):
                response = await _callback(request, self.key, self.client_id, self.client_secret,
                                           self.redirect_uri, self.is_owner)
                await response(scope, receive, send)
                return
        await self.app(scope, receive, send)


def middleware(env: dict[str, str], base_url: str, is_owner) -> list[Middleware]:
    """서버를 띄울 때 run 의 middleware 로 넘길 것."""
    return [Middleware(
        CallbackSplit,
        key=signing_key(env["JWT_SIGNING_KEY"]),
        client_id=env["GITHUB_CLIENT_ID"],
        client_secret=env["GITHUB_CLIENT_SECRET"],
        redirect_uri=base_url + CALLBACK_PATH,
        is_owner=is_owner,
    )]
