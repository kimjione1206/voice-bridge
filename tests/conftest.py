"""모든 시험에 걸리는 보호: 시험이 뒤에서 돌린 새 대화 열기가 남은 채 끝나지 않게 한다."""

import asyncio

import pytest

import tools


@pytest.fixture(autouse=True)
async def 뒤에서_도는_일_없이_끝내기(monkeypatch, tmp_path):
    # monkeypatch·tmp_path 를 받아 두면 이 정리가 그 둘보다 먼저 돈다.
    # 자료 폴더가 진짜 자리로 되돌아가기 전에 남은 일을 취소해, 진짜 ~/.claude/voice-bridge 에 쓰지 못하게 한다
    yield
    남은 = [task for task in tools._background if not task.done()]
    if not 남은:
        return
    for task in 남은:
        task.cancel()
    await asyncio.gather(*남은, return_exceptions=True)
    pytest.fail(f"뒤에서 도는 새 대화 열기 {len(남은)}개가 남은 채 시험이 끝났어요")
