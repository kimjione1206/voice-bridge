import speech


def 보고(**바꿀_것):
    data = {"at": 1000, "recap": None, "ask": None, "actions": [], "text": "", "reason": "end"}
    data.update(바꿀_것)
    return data


def test_report_text_요약과_질문():
    r = 보고(recap="올렸어요.", ask="공개할까요?", actions=["공개", "보류"], text="긴 답" * 200)
    assert (
        speech.report_text("비서실", r, "조사 끝")
        == "비서실 대화입니다. 올렸어요. 사용자께 묻습니다. 공개할까요? 고를 답은 공개 또는 보류입니다."
    )


def test_report_text_요약만():
    assert speech.report_text("비서실", 보고(recap="올렸어요.", text="네, 됐어요."), "조사 끝") == "비서실 대화입니다. 올렸어요."
    # actions 열쇠가 없어도 된다
    r = 보고(recap="올렸어요.")
    del r["actions"]
    assert speech.report_text("비서실", r, "") == "비서실 대화입니다. 올렸어요."


def test_report_text_요약_없고_짧은_답():
    assert speech.report_text("비서실", 보고(text="네, 됐어요."), "조사 끝") == "비서실 대화입니다. 네, 됐어요."
    # 딱 300자는 그대로 읽는다
    assert speech.report_text("비서실", 보고(text="가" * 300), "") == "비서실 대화입니다. " + "가" * 300


def test_report_text_요약_없고_긴_답():
    assert (
        speech.report_text("비서실", 보고(text="가" * 301), "조사 끝")
        == "비서실 대화입니다. 조사 끝 자세히 들으실 수 있어요."
    )
    assert (
        speech.report_text("비서실", 보고(text="가" * 301), "")
        == "비서실 대화입니다. 아직 보고가 없어요. 자세히 들으실 수 있어요."
    )


def test_report_text_아무것도_없음():
    assert speech.report_text("비서실", None, "") == "비서실 대화입니다. 아직 보고가 없어요."
    # 보고는 없고 앱의 한 줄 상태만 있으면 그것을 읽는다
    assert speech.report_text("비서실", None, "조사 끝") == "비서실 대화입니다. 조사 끝"
    # 빈 답은 짧은 답으로 보지 않는다
    assert speech.report_text("비서실", 보고(text=""), "") == "비서실 대화입니다. 아직 보고가 없어요."


def test_state_word():
    assert speech.state_word(None) == "잠듦"
    assert speech.state_word({"at": 1000, "busy": True, "since": 900}) == "일하는 중"
    assert speech.state_word({"at": 1000, "busy": False, "since": 900}) == "쉬는 중"


def test_list_text():
    rows = [
        {"title": "비서실", "state": "일하는 중", "has_new": True, "has_question": True},
        {"title": "가계부", "state": "잠듦", "has_new": False, "has_question": False},
    ]
    실패 = {"at": 1000, "status": "failed", "title": "조사", "error": "대화 카드가 생기지 않았어요."}
    assert speech.list_text(rows, False, 실패) == (
        "접수 대화가 잠들어 있어요. 폰의 클로드 앱에서 음성 접수 대화에 아무 글이나 보내 깨워 주세요."
        " 방금 요청하신 새 대화를 열지 못했어요. 제목은 조사입니다. 대화 카드가 생기지 않았어요."
        " 대화는 2개예요."
        " 1번 비서실, 일하는 중, 새 보고 있음, 질문 있음."
        " 2번 가계부, 잠듦."
    )
    # 오류 글이 없거나 비면 문장을 깔끔히 끝낸다(띄어쓰기 두 칸 없음)
    for 오류_없음 in ({"at": 1000, "status": "failed", "title": "조사"}, {**실패, "error": ""}):
        assert speech.list_text([], True, 오류_없음) == (
            "접수 대화가 깨어 있어요. 방금 요청하신 새 대화를 열지 못했어요. 제목은 조사입니다. 대화는 0개예요."
        )
    여는_중 = {"at": 1000, "status": "opening", "title": "조사"}
    assert speech.list_text([], True, 여는_중) == (
        "접수 대화가 깨어 있어요. 새 대화를 여는 중이에요. 제목은 조사입니다. 대화는 0개예요."
    )
    # 다 열린 새 대화(ok)나 요청이 없을 때는 아무 말도 덧붙이지 않는다
    assert speech.list_text([], True, {"at": 1000, "status": "ok", "title": "조사"}) == "접수 대화가 깨어 있어요. 대화는 0개예요."
    assert speech.list_text([rows[1]], True, None) == "접수 대화가 깨어 있어요. 대화는 1개예요. 1번 가계부, 잠듦."


def test_긴_제목은_서른_자까지():
    긴_제목 = "가나다라마바사아자차" * 7  # 70자
    앞 = 긴_제목[:30]
    assert speech.report_text(긴_제목, None, "조사 끝") == f"{앞} 대화입니다. 조사 끝"
    rows = [{"title": 긴_제목, "state": "쉬는 중", "has_new": False, "has_question": False}]
    여는_중 = {"at": 1000, "status": "opening", "title": 긴_제목}
    assert speech.list_text(rows, True, 여는_중) == (
        f"접수 대화가 깨어 있어요. 새 대화를 여는 중이에요. 제목은 {앞}입니다. 대화는 1개예요. 1번 {앞}, 쉬는 중."
    )
    # 딱 30자는 그대로
    assert speech.report_text(앞, None, "") == f"{앞} 대화입니다. 아직 보고가 없어요."


def test_ago():
    now = 10_000_000_000
    assert speech.ago(None, now) == ""
    assert speech.ago(now - 30_000, now) == "방금"
    assert speech.ago(now - 59_999, now) == "방금"
    assert speech.ago(now - 60_000, now) == "1분 전에"
    assert speech.ago(now - 12 * 60_000 - 59_000, now) == "12분 전에"
    assert speech.ago(now - 3 * 3_600_000 - 1000, now) == "3시간 전에"
    assert speech.ago(now - 2 * 86_400_000 - 5 * 3_600_000, now) == "2일 전에"


def test_pictures_text():
    now = 10_000_000_000
    assert speech.pictures_text("격투", 1, now - 12 * 60_000, "", now) == (
        "격투 대화에 가장 최근에 남은 그림 한 장입니다. 가장 최근 그림은 12분 전에 남은 것이에요.")
    assert speech.pictures_text("격투", 2, None, "", now) == "격투 대화에 가장 최근에 남은 그림 두 장입니다."
    assert speech.pictures_text("격투", 3, now, "게임 화면이에요.", now) == (
        "격투 대화에 가장 최근에 남은 그림 세 장입니다. 가장 최근 그림은 방금 남은 것이에요."
        " 그 대화가 붙인 설명입니다. 게임 화면이에요.")
    assert speech.pictures_text("격투", 1, None, "설명", now) == (
        "격투 대화에 가장 최근에 남은 그림 한 장입니다. 그 대화가 붙인 설명입니다. 설명")
    긴_제목 = "가나다라마바사아자차" * 7
    assert speech.pictures_text(긴_제목, 1, None, "", now) == f"{긴_제목[:30]} 대화에 가장 최근에 남은 그림 한 장입니다."


def test_model_word():
    assert speech.model_word("claude-opus-5-5") == "오퍼스 5.5"
    assert speech.model_word("claude-sonnet-5") == "소넷 5"
    assert speech.model_word("claude-haiku-4-5-20251001") == "하이쿠 4.5"
    assert speech.model_word("claude-fable-5-2") == "페이블 5.2"
    assert speech.model_word("이상한 이름") == "이상한 이름"
