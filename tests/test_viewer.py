import io
import time
from urllib.parse import parse_qs, urlsplit

import httpx2
import pytest
from fastmcp import FastMCP
from PIL import Image
from starlette.responses import PlainTextResponse

import bridge
import pictures
import server
import viewer

주인_번호 = "12345678"
ENV = {"GITHUB_CLIENT_ID": "가짜-아이디", "GITHUB_CLIENT_SECRET": "가짜-비밀", "JWT_SIGNING_KEY": "가짜-열쇠",
       "PUBLIC_URL": "https://bridge.example.com", "OWNER_GITHUB_ID": 주인_번호}
BASE = "https://bridge.example.com"
KEY = viewer.signing_key(ENV["JWT_SIGNING_KEY"])
돌아올_주소 = "https://bridge.example.com/auth/callback"
is_owner = server.owner_check(주인_번호)
진짜_github_user_id = viewer.github_user_id  # 자리 준비가 막아 두기 전의 것
없는_번호 = "0a1b2c3d"


@pytest.fixture(autouse=True)
def 자리(tmp_path, monkeypatch):
    # 진짜 ~/.claude 는 건드리지 않고, 깃허브에도 닿지 않는다
    monkeypatch.setattr(bridge, "BASE", tmp_path / "voice-bridge")
    monkeypatch.setattr(pictures, "TRANSCRIPTS_GLOB", str(tmp_path / "projects" / "*" / "{cli_id}.jsonl"))
    bridge.ensure_dirs()

    async def 부르면_안_됨(*args):
        raise AssertionError("깃허브에 물으면 안 된다")

    monkeypatch.setattr(viewer, "github_user_id", 부르면_안_됨)


def 앱():
    mcp = FastMCP("테스트")
    viewer.register(mcp, ENV, BASE, is_owner)
    return mcp.http_app(middleware=viewer.middleware(ENV, BASE, is_owner))


def 손님(app):
    return httpx2.AsyncClient(transport=httpx2.ASGITransport(app=app), base_url=BASE)


def 묶음(caption="<b>굵게</b>", title="격투 <게임>"):
    buf = io.BytesIO()
    Image.new("RGB", (20, 20), (255, 0, 0)).save(buf, "JPEG")
    data = buf.getvalue()
    return pictures.save([pictures.Picture(data, 1000, caption)], title, "local_x"), data


def 표(sub=주인_번호, key=KEY, 남은_초=600):
    return viewer.sign({"sub": sub, "exp": int(time.time()) + 남은_초}, key)


def 쿠키(response, name):
    """Set-Cookie 가운데 그 이름의 것(속성까지 한 줄). 없으면 None."""
    for line in response.headers.get_list("set-cookie"):
        if line.startswith(name + "="):
            return line
    return None


def 쿠키_값(line):
    return line.split(";", 1)[0].split("=", 1)[1]


def 속성(line):
    return {part.strip().split("=", 1)[0].lower(): (part.strip().split("=", 1) + [""])[1]
            for part in line.split(";")[1:]}


def 공통_머리를_본다(r):
    assert "private" in r.headers["cache-control"] and "no-store" in r.headers["cache-control"]
    assert r.headers["referrer-policy"] == "no-referrer"
    assert r.headers["x-robots-tag"] == "noindex"
    assert r.headers["x-content-type-options"] == "nosniff"
    assert r.headers["x-frame-options"] == "DENY"
    if r.headers.get("content-type", "").startswith("text/html"):
        assert r.headers["content-security-policy"] == (
            "default-src 'none'; img-src 'self'; style-src 'unsafe-inline'; frame-ancestors 'none'")


def test_서명():
    값 = {"sub": 주인_번호, "exp": int(time.time()) + 60}
    token = viewer.sign(값, KEY)
    assert viewer.unsign(token, KEY) == 값
    for i in range(len(token)):
        바뀐 = token[:i] + ("A" if token[i] != "A" else "B") + token[i + 1:]
        assert viewer.unsign(바뀐, KEY) is None
    assert viewer.unsign(token, viewer.signing_key("다른 열쇠")) is None
    assert viewer.unsign(viewer.sign({"login": "x", "exp": int(time.time()) - 1}, KEY), KEY) is None
    assert viewer.unsign(viewer.sign({"login": "x"}, KEY), KEY) is None  # exp 가 없음
    assert viewer.unsign(viewer.sign({"login": "x", "exp": "내일"}, KEY), KEY) is None
    for 모양 in (None, "", ".", "abc", "a.b.c", token + ".x", "가.나"):
        assert viewer.unsign(모양, KEY) is None
    assert viewer.signing_key("가") != "가".encode()
    assert len(viewer.signing_key("가")) == 32


async def test_로그인_없으면_깃허브로():
    batch, data = 묶음()
    async with 손님(앱()) as c:
        있음 = await c.get(f"/p/{batch}")
        없음 = await c.get(f"/p/{없는_번호}")
    for r in (있음, 없음):
        assert r.status_code == 302
        공통_머리를_본다(r)
        주소 = r.headers["location"]
        assert 주소.startswith(viewer.AUTHORIZE_URL + "?")
        q = parse_qs(urlsplit(주소).query)
        assert set(q) == {"client_id", "redirect_uri", "state"}  # scope 는 보내지 않는다
        assert q["client_id"] == [ENV["GITHUB_CLIENT_ID"]]
        assert q["redirect_uri"] == [돌아올_주소]
        state = q["state"][0]
        assert state.startswith("view.")
        line = 쿠키(r, "cc_state")
        attrs = 속성(line)
        assert {"httponly", "secure"} <= set(attrs)
        assert attrs["samesite"].lower() == "lax"
        assert attrs["path"] == "/auth/callback" and attrs["max-age"] == "600"
        payload = viewer.unsign(state.removeprefix("view."), KEY)
        assert payload["n"] == 쿠키_값(line)
        assert 0 < payload["exp"] - time.time() <= 600
        assert data not in r.content
    assert parse_qs(urlsplit(있음.headers["location"]).query)["state"] != parse_qs(urlsplit(없음.headers["location"]).query)["state"]
    assert viewer.unsign(parse_qs(urlsplit(있음.headers["location"]).query)["state"][0][5:], KEY)["next"] == f"/p/{batch}"


async def test_번호_모양이_다르면_404():
    async with 손님(앱()) as c:
        for 길 in ("/p/ABCDEF12", "/p/abc", "/p/0a1b2c3d0"):
            r = await c.get(길)
            assert r.status_code == 404 and "location" not in r.headers
            assert "그림을 찾지 못했어요. 그림은 일주일 뒤에 지워져요." in r.text
            공통_머리를_본다(r)


async def test_로그인_없이_그림_파일은_403():
    batch, data = 묶음()
    async with 손님(앱()) as c:
        for 길 in (f"/p/{batch}/1", f"/p/{없는_번호}/1", "/p/zz/1"):
            r = await c.get(길)
            assert r.status_code == 403 and "location" not in r.headers
            assert "로그인이 필요해요." in r.text and data not in r.content
            공통_머리를_본다(r)


async def test_로그인하면_보인다():
    batch, data = 묶음()
    async with 손님(앱()) as c:
        쪽 = await c.get(f"/p/{batch}", headers={"Cookie": f"cc_view={표()}"})
        파일 = await c.get(f"/p/{batch}/1", headers={"Cookie": f"cc_view={표()}"})
    assert 쪽.status_code == 200 and 쪽.headers["content-type"].startswith("text/html")
    assert f'<img src="/p/{batch}/1" alt="그림 1">' in 쪽.text
    assert "&lt;b&gt;굵게&lt;/b&gt;" in 쪽.text and "<b>" not in 쪽.text
    assert "격투 &lt;게임&gt; 그림" in 쪽.text
    assert '<meta name="viewport" content="width=device-width, initial-scale=1">' in 쪽.text
    assert "max-width: 100%" in 쪽.text
    assert 파일.status_code == 200 and 파일.headers["content-type"] == "image/jpeg"
    assert 파일.content == data
    for r in (쪽, 파일):
        공통_머리를_본다(r)


async def test_없는_묶음과_없는_번호는_404():
    batch, _ = 묶음()
    async with 손님(앱()) as c:
        for 길 in (f"/p/{없는_번호}", f"/p/{없는_번호}/1", f"/p/{batch}/2", f"/p/{batch}/0", f"/p/{batch}/x",
                  "/p/ABCDEF12", "/p/ABCDEF12/1"):
            r = await c.get(길, headers={"Cookie": f"cc_view={표()}"})
            assert r.status_code == 404, 길
            assert "그림을 찾지 못했어요. 그림은 일주일 뒤에 지워져요." in r.text
            공통_머리를_본다(r)


async def test_틀린_표는_로그인_안_한_것():
    batch, data = 묶음()
    틀린_표들 = [표(key=viewer.signing_key("다른 열쇠")), 표(남은_초=-1), 표(sub="87654321"), 표(sub=int(주인_번호)),
             viewer.sign({"login": "owner", "exp": int(time.time()) + 60}, KEY),  # 번호 없이 로그인 이름만
             viewer.sign({"exp": int(time.time()) + 60}, KEY), "garbage"]
    async with 손님(앱()) as c:
        for 틀린 in 틀린_표들:
            r = await c.get(f"/p/{batch}", headers={"Cookie": f"cc_view={틀린}"})
            assert r.status_code == 302 and r.headers["location"].startswith(viewer.AUTHORIZE_URL)
            r = await c.get(f"/p/{batch}/1", headers={"Cookie": f"cc_view={틀린}"})
            assert r.status_code == 403 and data not in r.content


def 돌아오기_요청(next_="/p/0a1b2c3d", nonce="nonce-1", 남은_초=600, key=KEY):
    state = "view." + viewer.sign({"n": nonce, "next": next_, "exp": int(time.time()) + 남은_초}, key)
    return state, {"Cookie": f"cc_state={nonce}"}


def 깃허브(monkeypatch, user_id):
    불림 = []

    async def 가짜(code, client_id, client_secret, redirect_uri):
        불림.append({"code": code, "client_id": client_id, "client_secret": client_secret, "redirect_uri": redirect_uri})
        return user_id

    monkeypatch.setattr(viewer, "github_user_id", 가짜)
    return 불림


async def test_돌아오기_주인(monkeypatch):
    불림 = 깃허브(monkeypatch, 주인_번호)
    batch, data = 묶음()
    state, headers = 돌아오기_요청(next_=f"/p/{batch}")
    async with 손님(앱()) as c:
        r = await c.get("/auth/callback", params={"code": "코드-1", "state": state}, headers=headers)
        assert r.status_code == 302 and r.headers["location"] == f"/p/{batch}"
        공통_머리를_본다(r)
        assert 불림 == [{"code": "코드-1", "client_id": ENV["GITHUB_CLIENT_ID"],
                        "client_secret": ENV["GITHUB_CLIENT_SECRET"], "redirect_uri": 돌아올_주소}]
        line = 쿠키(r, "cc_view")
        attrs = 속성(line)
        assert {"httponly", "secure"} <= set(attrs)
        assert attrs["samesite"].lower() == "lax"
        assert attrs["path"] == "/p" and attrs["max-age"] == "2592000"
        assert viewer.unsign(쿠키_값(line), KEY)["sub"] == 주인_번호
        # cc_state 는 지운다
        지움 = 속성(쿠키(r, "cc_state"))
        assert 지움["max-age"] == "0" and 지움["path"] == "/auth/callback"
        r = await c.get(f"/p/{batch}", headers={"Cookie": f"cc_view={쿠키_값(line)}"})
        assert r.status_code == 200 and f'<img src="/p/{batch}/1"' in r.text


async def test_돌아오기_주인_아님(monkeypatch):
    깃허브(monkeypatch, "87654321")
    state, headers = 돌아오기_요청()
    async with 손님(앱()) as c:
        r = await c.get("/auth/callback", params={"code": "코드", "state": state}, headers=headers)
    assert r.status_code == 403 and "이 계정으로는 볼 수 없어요." in r.text
    assert 쿠키(r, "cc_view") is None
    공통_머리를_본다(r)


async def test_돌아오기_틀린_요청(monkeypatch):
    불림 = 깃허브(monkeypatch, 주인_번호)
    좋은_state, 좋은_쿠키 = 돌아오기_요청()
    한_글자 = 좋은_state[:-1] + ("A" if 좋은_state[-1] != "A" else "B")
    틀린_것들 = [
        ({"state": 좋은_state}, 좋은_쿠키),                                  # code 없음
        ({"code": "코드", "state": "view."}, 좋은_쿠키),                    # state 가 표시뿐
        ({"code": "코드", "state": 한_글자}, 좋은_쿠키),                     # 한 글자 바꿈
        ({"code": "코드", "state": 돌아오기_요청(남은_초=-1)[0]}, 좋은_쿠키),  # exp 지남
        ({"code": "코드", "state": 돌아오기_요청(key=b"x" * 32)[0]}, 좋은_쿠키),  # 다른 열쇠
        ({"code": "코드", "state": 좋은_state}, {}),                          # cc_state 없음
        ({"code": "코드", "state": 좋은_state}, {"Cookie": "cc_state=other-value"}),
        ({"code": "코드", "state": 돌아오기_요청(next_="https://evil.example")[0]}, 좋은_쿠키),
        ({"code": "코드", "state": 돌아오기_요청(next_="/mcp")[0]}, 좋은_쿠키),
        ({"code": "코드", "state": 돌아오기_요청(next_="/p/0a1b2c3d/1")[0]}, 좋은_쿠키),
    ]
    async with 손님(앱()) as c:
        for params, headers in 틀린_것들:
            r = await c.get("/auth/callback", params=params, headers=headers)
            assert r.status_code == 400, params
            assert "로그인 요청이 맞지 않거나 시간이 지났어요. 그림 주소를 다시 눌러 주세요." in r.text
            assert 쿠키(r, "cc_view") is None
            공통_머리를_본다(r)
    assert 불림 == []


async def test_돌아오기_깃허브_실패(monkeypatch):
    깃허브(monkeypatch, None)
    state, headers = 돌아오기_요청()
    async with 손님(앱()) as c:
        r = await c.get("/auth/callback", params={"code": "코드", "state": state}, headers=headers)
    assert r.status_code == 502 and "깃허브에 확인하지 못했어요. 그림 주소를 다시 눌러 주세요." in r.text
    assert 쿠키(r, "cc_view") is None
    공통_머리를_본다(r)


async def test_커넥터_로그인의_돌아오기는_그대로(monkeypatch):
    불림 = 깃허브(monkeypatch, 주인_번호)
    받은 = []

    async def 안쪽(scope, receive, send):
        받은.append((scope["method"], scope["path"], scope["query_string"]))
        await PlainTextResponse("안쪽 앱", status_code=299)(scope, receive, send)

    [m] = viewer.middleware(ENV, BASE, is_owner)
    app = m.cls(안쪽, *m.args, **m.kwargs)
    state, headers = 돌아오기_요청()
    요청들 = [
        ("GET", "/auth/callback", {"code": "c", "state": "abc_DEF-123"}),  # 커넥터 로그인의 state
        ("GET", "/auth/callback", {"code": "c"}),                         # state 없음
        ("GET", "/auth/callback", {"code": "c", "state": "xview." + state[5:]}),
        ("GET", "/auth/callback/x", {"code": "c", "state": state}),
        ("POST", "/auth/callback", {"code": "c", "state": state}),
    ]
    async with 손님(app) as c:
        for method, path, params in 요청들:
            r = await c.request(method, path, params=params, headers=headers)
            assert r.status_code == 299 and r.text == "안쪽 앱", (method, path, params)
    assert [(m_, p) for m_, p, _ in 받은] == [(m_, p) for m_, p, _ in 요청들]
    assert 불림 == []
    # 그림 쪽 state 는 가로챈다(안쪽 앱은 받지 않는다)
    async with 손님(app) as c:
        r = await c.get("/auth/callback", params={"code": "c", "state": state}, headers=headers)
    assert r.status_code == 302 and len(받은) == len(요청들) and len(불림) == 1


@pytest.mark.parametrize("응답, 기대", [
    ({"id": 12345678, "login": "owner"}, "12345678"),
    ({"login": "owner"}, None),                 # 번호 없음
    ({"id": "12345678", "login": "owner"}, None),  # 정수가 아님
    ({"id": True}, None),
])
async def test_깃허브_번호_읽기(monkeypatch, 응답, 기대):
    # 깃허브에 닿지 않고, 두 요청(토큰 받기, /user)에 가짜로 답한다(토큰은 머리말에 실리므로 영문)
    def 답(request):
        if str(request.url) == viewer.TOKEN_URL:
            return httpx2.Response(200, json={"access_token": "fake-token"})
        assert str(request.url) == viewer.USER_URL
        return httpx2.Response(200, json=응답)

    진짜_client = httpx2.AsyncClient
    monkeypatch.setattr(viewer.httpx2, "AsyncClient",
                        lambda **kw: 진짜_client(transport=httpx2.MockTransport(답), **kw))
    assert await 진짜_github_user_id("코드", "아이디", "비밀", 돌아올_주소) == 기대
