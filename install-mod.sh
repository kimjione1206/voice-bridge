#!/bin/bash
# 모드 설치: mod/voice-bridge/ 를 ~/.claude/mods/voice-bridge/ 로 복사한다(형식 폴더와 시험은 빼고).
# 전역 설정(~/.claude/settings.json 의 CLAUDE_CODE_PLUGIN_DIRS)에 경로를 더하는 일은 따로, 직접 한다.
cd "$(dirname "$0")" || exit 1
DEST="$HOME/.claude/mods/voice-bridge"
mkdir -p "$DEST"
rsync -a --delete --exclude '.claude-plugin/types' --exclude tests --exclude tsconfig.json mod/voice-bridge/ "$DEST/"
echo "설치했어요: $DEST"
if grep -q 'mods/voice-bridge' "$HOME/.claude/settings.json" 2>/dev/null; then
  echo "전역 설정에 경로가 있어요. 새로 켜지는 대화부터 이 모드가 돌아요."
else
  echo "전역 설정에는 아직 경로가 없어요. 설정을 고치기 전까지는 어떤 대화에도 붙지 않아요."
fi
