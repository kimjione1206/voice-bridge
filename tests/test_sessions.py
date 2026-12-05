import json
import unicodedata

import pytest

import sessions


@pytest.fixture(autouse=True)
def 카드_폴더(tmp_path, monkeypatch):
    # 진짜 앱의 카드 폴더는 읽지 않는다
    monkeypatch.setattr(sessions, "CARDS_GLOB", str(tmp_path / "*" / "*" / "local_*.json"))
    return tmp_path


def 카드_쓰기(폴더, local_id, **바꿀_것):
    data = {
        "sessionId": local_id,
        "cliSessionId": "cli-" + local_id,
        "title": "제목",
        "cwd": "/Users/someone/프로젝트A",
        "isArchived": False,
        "lastActivityAt": 1000,
        "postTurnSummary": None,
        "model": "무시할 열쇠",
    }
    data.update(바꿀_것)
    path = 폴더 / "account" / "org" / f"{local_id}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    return path


def 카드(local_id, title="제목", cwd="/Users/someone/프로젝트A", last=1000, detail=""):
    return sessions.Card(local_id, "cli-" + local_id, title, cwd, last, detail)


def test_load_cards_거르기와_순서(카드_폴더):
    카드_쓰기(카드_폴더, "local_aaa111", lastActivityAt=100)
    카드_쓰기(카드_폴더, "local_bbb222", lastActivityAt=300, postTurnSummary={"status_detail": "조사 끝"})
    카드_쓰기(카드_폴더, "local_ccc333", lastActivityAt=200, postTurnSummary={"other": 1})
    카드_쓰기(카드_폴더, "local_ddd444", isArchived=True)
    없는_cli = 카드_쓰기(카드_폴더, "local_eee555")
    data = json.loads(없는_cli.read_text())
    del data["cliSessionId"]
    없는_cli.write_text(json.dumps(data))
    (카드_폴더 / "account" / "org" / "local_fff666.json").write_text("{깨진", encoding="utf-8")
    카드_쓰기(카드_폴더, "local_ggg777", title=None)
    카드_쓰기(카드_폴더, "local_hhh888", lastActivityAt="어제")
    없는_cwd = 카드_쓰기(카드_폴더, "local_iii999")
    data = json.loads(없는_cwd.read_text())
    del data["cwd"]
    없는_cwd.write_text(json.dumps(data))

    cards = sessions.load_cards()

    assert [c.local_id for c in cards] == ["local_bbb222", "local_ccc333", "local_aaa111"]
    assert cards[0] == sessions.Card(
        "local_bbb222", "cli-local_bbb222", "제목", "/Users/someone/프로젝트A", 300, "조사 끝"
    )
    assert cards[1].status_detail == ""
    assert cards[2].status_detail == ""


def test_find_번호로():
    a = 카드("local_ab12cd34-0000-0000-0000-000000000001", title="하나")
    b = 카드("local_ab99ef56-0000-0000-0000-000000000002", title="둘")
    cards = [a, b]
    assert sessions.find("local_ab12cd34-0000-0000-0000-000000000001", cards) == a
    assert sessions.find("ab12", cards) == a
    assert sessions.find("ab99ef", cards) == b
    # 번호는 대소문자를 가리지 않는다
    assert sessions.find("AB12", cards) == a
    assert sessions.find("LOCAL_AB12CD34-0000-0000-0000-000000000001", cards) == a
    # 네 글자보다 짧으면 번호로 보지 않는다
    with pytest.raises(LookupError):
        sessions.find("ab1", cards)


def test_find_제목_일부로():
    비서실 = 카드("local_111111", title="비서실 · 메인")
    다른 = 카드("local_222222", title="Budget 가계부")
    cards = [비서실, 다른]
    assert sessions.find("비서실", cards) == 비서실
    assert sessions.find(unicodedata.normalize("NFD", "비서실"), cards) == 비서실
    assert sessions.find("budget", cards) == 다른
    # 카드 제목이 NFD 로 와도 찾는다
    nfd_카드 = 카드("local_333333", title=unicodedata.normalize("NFD", "음성 접수"))
    assert sessions.find("음성 접수", [nfd_카드]) == nfd_카드


def test_find_여러_개면_되묻는다():
    a = 카드("local_aa11bb22", title="음성 새 대화")
    b = 카드("local_cc33dd44", title="음성 새 대화")
    with pytest.raises(LookupError) as e:
        sessions.find("음성 새 대화", [a, b])
    글 = str(e.value)
    assert 글 == "여러 개예요: aa11bb 음성 새 대화, cc33dd 음성 새 대화"
    assert "aa11bb" in 글 and "cc33dd" in 글


def test_find_여러_개는_다섯까지만():
    cards = [카드(f"local_{i}{i}{i}{i}aa", title="음성 새 대화") for i in range(1, 8)]
    with pytest.raises(LookupError) as e:
        sessions.find("음성", cards)
    assert str(e.value) == (
        "여러 개예요: 1111aa 음성 새 대화, 2222aa 음성 새 대화, 3333aa 음성 새 대화, "
        "4444aa 음성 새 대화, 5555aa 음성 새 대화. 그 밖에 2개가 더 있어요."
    )


def test_find_없으면():
    with pytest.raises(LookupError) as e:
        sessions.find("없는 제목", [카드("local_aa11bb22", title="비서실")])
    assert str(e.value) == "그런 대화를 찾지 못했어요"


def test_짧은_번호와_폴더_이름():
    c = 카드("local_ab12cd34-0000", cwd="/Users/someone/projects/voice-bridge")
    assert sessions.short_id(c) == "ab12cd"
    assert sessions.folder_name(c) == "voice-bridge"
