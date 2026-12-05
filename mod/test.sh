#!/bin/bash
# 가장 새 엔진으로 voice-bridge 모드의 시험을 돌린다. 시험이 하나라도 실패하면 0이 아닌 값으로 끝난다.
set -euo pipefail
cd "$(dirname "$0")"
CLAUDE="$(ls -d "$HOME/Library/Application Support/Claude/claude-code"/*/*/claude.app/Contents/MacOS/claude | sort -V | tail -1)"
"$CLAUDE" plugin test voice-bridge
