# Voice Bridge

Talk to the Claude Code sessions on your Mac from the Claude mobile app's voice mode. A small MCP server (behind GitHub login and a Cloudflare Tunnel) and a mod for the Claude desktop app let voice Claude list your sessions, read out what each one reported, send your next prompt, stop a turn, open a new session and show you a screenshot. Spoken texts are Korean for now. This is a personal project and is not affiliated with or endorsed by Anthropic.

아래부터는 한국어 설명입니다.

## 왜 만들었나

저는 맥의 클로드 앱에서 코드 대화를 여러 개 열어 두고 일을 시킵니다. 자리를 비우면 그 대화들이 어디까지 했는지 볼 수 없고, 다음 지시도 못 넣는 것이 답답했습니다. 폰의 클로드 앱에는 음성 모드가 있고 직접 만든 커넥터를 붙일 수 있어서, 걸어 다니면서 말로 물어보고 말로 시키는 다리를 놓아 봤습니다.

음성 쪽 클로드는 일을 하지 않습니다. 맥에 있는 대화들이 일을 하고, 음성 쪽은 제 귀와 손 노릇만 합니다. 각 대화가 차례를 마칠 때 스스로 쓴 요약을 그대로 읽어 주고, 제가 한 말을 그 대화에 글로 넣어 줍니다.

## 어떻게 움직이나

```mermaid
flowchart TD
    phone["폰 클로드 앱의 음성 모드"] -->|"말로 묻고 시킴"| conn["클로드의 커스텀 커넥터"]
    conn --> tunnel["공개 주소<br/>(클라우드플레어 터널)"]
    tunnel --> login["깃허브 로그인<br/>내 계정 번호만 통과"]
    login --> server

    subgraph mac["내 맥"]
        server["Voice Bridge 서버<br/>(127.0.0.1에서만 열림)"]
        inbox["쪽지함 (inbox 폴더)"]
        outbox["우편함 (outbox 폴더)"]
        mod["각 코드 대화 안의 모드<br/>2초마다 쪽지함 확인"]
        session["코드 대화"]
        reception["'음성 접수' 대화의 모드"]
        sleeping["잠든 코드 대화"]
        transcript["대화 기록 파일"]

        server -->|"보낼 글, 멈추기를 쪽지로 남김"| inbox
        inbox --> mod
        mod -->|"대화가 쉬는 순간 내 글로 넣음"| session
        session -->|"차례 끝 요약과 마지막 답"| outbox
        outbox -->|"읽어서 말할 글로 조립"| server
        server -.->|"깨우기 쪽지"| reception
        reception -.->|"앱에 부탁해 깨움"| sleeping
        server -.->|"최근 화면 그림 찾기"| transcript
    end

    server -->|"읽어 줄 글과 그림 주소"| phone
```

서버는 클로드 앱 안으로 직접 들어가지 못합니다. 그래서 `~/.claude/voice-bridge/` 폴더에 쪽지 파일을 놓고, 모든 대화의 엔진에서 도는 모드가 2초마다 자기 쪽지함을 봅니다. 모드는 대화가 쉬는 순간 쪽지의 글을 사용자가 친 글로 넣고, 차례가 끝나면 요약과 마지막 답을 우편함에 남깁니다. 서버는 그 우편함을 읽어 음성이 읽을 글로 조립합니다.

음성 클로드가 쓰는 도구는 일곱 개입니다.

| 도구 | 하는 일 |
|---|---|
| `list_sessions` | 대화 목록과 상태(일하는 중, 쉬는 중, 잠듦), 새 보고가 있는지 |
| `get_reports` | 각 대화가 쓴 차례 끝 요약을 그대로 읽기 |
| `get_detail` | 마지막 답 전문 |
| `send_prompt` | 고른 대화에 내 글 넣기. 잠든 대화는 깨운 뒤 넣음 |
| `new_session` | 새 대화 열기. 모델을 고를 수 있음. 기본으로 꺼져 있음 |
| `stop_session` | 지금 하는 일 멈추기 |
| `get_images` | 그 대화에 남은 최근 화면 그림을 보여 주고, 폰에서 열어 볼 주소도 줌 |

파일을 읽어 주거나 명령을 실행하는 도구는 일부러 넣지 않았습니다.

## 먼저 알아 둘 것

설치하기 전에 [SECURITY.md](SECURITY.md)를 꼭 읽어 주세요. 이 도구는 맥에 있는 코드 대화에 바깥에서 닿는 문을 하나 만듭니다. 잠금이 뚫리면 그 대화들이 할 수 있는 일을 남이 시킬 수 있습니다.

그리고 이 도구는 클로드 앱의 내부 동작에 기대고 있습니다. 대화 카드 파일의 자리와 모양, 대화 기록 파일의 형식, 모드가 쓰는 기능은 앱이 바뀌면 달라질 수 있고, 그러면 이 도구도 깨집니다. 저는 2026년 11월 말의 맥용 클로드 앱(7.37095, 엔진 2.1.331)에서 만들고 확인했습니다.

## 필요한 것

맥과 클로드 데스크톱 앱(Code 탭, 모드를 쓸 수 있는 버전), 커넥터를 붙일 수 있는 클로드 계정과 폰의 클로드 앱, 클라우드플레어에 올려 둔 도메인 하나, 깃허브 계정이 있어야 합니다. 맥에는 `uv`와 `cloudflared`를 깔아 둡니다.

## 설치

순서가 깁니다. 한 번만 하면 됩니다.

**1. 받아서 준비하기**

```bash
git clone <이 저장소 주소> voice-bridge
```

```bash
cd voice-bridge && uv sync
```

**2. 깃허브에 로그인용 앱 만들기**

깃허브 설정의 Developer settings에서 OAuth App을 새로 만듭니다. Homepage URL에는 쓸 공개 주소(예를 들어 `https://bridge.example.com`)를, Authorization callback URL에는 그 뒤에 `/auth/callback`을 붙인 주소를 적습니다. 깃허브는 등록한 주소와 글자 하나까지 같은 주소만 받으니 정확히 적어야 합니다.

**3. 비밀 값 넣기**

```bash
cp .env.example .env && chmod 600 .env
```

`.env`를 열어 다섯 칸을 채웁니다. 깃허브 앱의 Client ID와 Client secret, 서명 열쇠(`openssl rand -hex 32`로 만든 값), 공개 주소, 그리고 내 깃허브 계정의 숫자 번호입니다. 숫자 번호는 `https://api.github.com/users/<내 깃허브 이름>`을 열면 `id`에 나옵니다. 이 번호와 같은 계정만 통과합니다. 하나라도 비어 있으면 서버가 켜지지 않습니다.

**4. 터널 만들기**

```bash
cloudflared tunnel login
```

```bash
cloudflared tunnel create voice-bridge
```

```bash
cloudflared tunnel route dns voice-bridge bridge.example.com
```

```bash
cp tunnel.example.yml tunnel.yml
```

`tunnel.yml`의 터널 번호, 인증 파일 경로, 주소를 자기 것으로 바꿉니다.

**5. 모드 놓기**

```bash
./install-mod.sh
```

모드가 `~/.claude/mods/voice-bridge/`에 복사됩니다. 그다음 `~/.claude/settings.json`의 `env` 아래에 `CLAUDE_CODE_PLUGIN_DIRS`를 만들고 그 경로를 적습니다(이미 다른 경로가 있으면 쌍점으로 이어 붙입니다). 클로드 앱을 한 번 껐다 켜면 모든 코드 대화에서 모드가 돕니다. 모드는 커넥터가 켜져 있을 때만 쪽지를 받습니다.

**6. 접수 대화 만들기**

클로드 앱에서 코드 대화를 하나 새로 열고 제목을 '음성 접수'로 바꿉니다. 권한은 기본 그대로 둡니다. 이 대화는 스스로는 아무 일도 하지 않고, 그 안의 모드가 잠든 대화를 깨우는 일 같은 앱 쪽 심부름을 대신 합니다. 아래 명령으로 그 대화의 번호를 찾아 설정 파일에 적습니다.

```bash
python3 -c "import json,glob,os;[print(json.load(open(p))['sessionId']) for p in glob.glob(os.path.expanduser('~/Library/Application Support/Claude/claude-code-sessions/*/*/local_*.json')) if json.load(open(p)).get('title')=='음성 접수']"
```

```bash
cp config.example.json config.json
```

`config.json`의 `reception`에 방금 나온 번호를 넣습니다. `models`는 가족 이름(fable, opus, sonnet, haiku)과 지금 앱이 받는 모델 이름의 짝입니다. 새 모델이 나오면 여기를 고칩니다.

**7. 켜고 커넥터 등록하기**

```bash
./start.sh
```

클로드 설정의 커넥터에서 커스텀 커넥터를 추가하고 주소에 공개 주소 뒤에 `/mcp`를 붙여 넣습니다. 깃허브 로그인을 마치면 연결됩니다. 도구마다 허락을 물을지 정할 수 있는데, 글을 넣는 도구 셋은 '승인 필요'로 두기를 권합니다.

끌 때는 이렇게 합니다. 꺼져 있으면 바깥 문이 닫히고 모드도 쪽지를 건드리지 않습니다.

```bash
./stop.sh
```

## 새 대화 열기를 켜려면

기본으로 꺼져 있습니다. 음성으로 연 새 대화는 권한을 묻지 않는 모드로 열리기 때문입니다. 자리에 없는 동안 권한 창에 답할 수 없으니 그렇게 만들었지만, 그만큼 위험합니다.

켜려면 클로드 앱에서 권한 무시 모드를 직접 고른 대화를 하나 열고, 그 대화에 일정 없는 예약 작업을 하나 만들어 달라고 합니다. 작업의 내용은 "파일을 건드리거나 명령을 실행하지 말고 '준비됐습니다'라고만 답한 뒤 다음 글을 기다리세요"로 둡니다. 예약 작업은 만든 대화의 폴더와 권한 모드를 물려받습니다. 그 작업의 이름(만들 때 정한 영문 이름)을 `config.json`의 `folders`에 `"부를 이름": "작업 이름"`으로 적으면, 음성으로 그 이름을 불러 새 대화를 열 수 있습니다. 폴더마다 작업을 하나씩 둡니다.

## 써 보기

통화에서 이렇게 말해 봅니다. "대화 목록 알려 줘", "새 보고 읽어 줘", "게임 대화에 이렇게 보내 줘. 점프 높이를 조금 낮춰 줘", "게임 대화 그림 보여 줘", "게임 대화 멈춰". 글을 넣는 도구는 음성 클로드가 보낼 글을 한 번 읽어 주고 "보내"라고 답한 뒤에만 부르게 부탁해 두었습니다.

## 아직 모자란 점

읽어 주는 글과 도구 설명이 모두 한국어입니다. 다른 언어로 쓰려면 `speech.py`와 `tools.py`의 글을 바꿔야 합니다.

모드를 새 판으로 다시 놓으면, 그때 일하던 대화가 받아 두었던 음성 글이 사라질 수 있습니다. 모드를 고칠 때는 커넥터를 끄고, 일하는 대화가 없을 때 해 주세요.

멈추기는 클로드가 더 움직이지 않게 할 뿐, 이미 돌고 있던 명령을 죽이지는 못합니다.

음성 통화에서 그림이 실제로 보이는지, 도구를 몇 초까지 기다려 주는지는 클로드 앱에 달려 있고 제가 다 확인하지 못했습니다. 아이폰 음성 모드에서 직접 만든 커넥터가 불리지 않는다는 보고도 본 적이 있습니다.

## 시험

```bash
uv run pytest -q
```

```bash
bash mod/test.sh
```

모드 시험은 엔진의 형식 파일이 `mod/voice-bridge/.claude-plugin/types/`에 있어야 돕니다. 저는 클로드 앱이 모드를 만들 때 같이 만들어 주는 것을 복사해 썼고, 저장소에는 넣지 않았습니다.

## 라이선스

MIT입니다. Claude와 Claude Code는 Anthropic의 상표이고, 이 프로젝트는 Anthropic과 관계가 없습니다.
