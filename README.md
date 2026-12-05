# Voice Bridge

Talk to the Claude Code sessions on your Mac from the Claude mobile app's voice mode. A small MCP server (behind GitHub login and a Cloudflare Tunnel) and a mod for the Claude desktop app let voice Claude list your sessions, read out what each one reported, send your next prompt, stop a turn, open a new session and show you a screenshot. Spoken texts are Korean for now. This is a personal project and is not affiliated with or endorsed by Anthropic.

## Why I built it

I keep several Claude Code sessions open in the Claude app on my Mac and hand them work. Once I step away, I can't see how far they got, and I can't give them the next instruction. The Claude app on my phone has a voice mode and lets you add your own connectors, so I built a bridge that lets me ask and instruct out loud while I walk around.

The voice Claude does no work itself. The sessions on the Mac do the work, and the voice side only acts as my ears and hands. It reads out the summary each session wrote at the end of its turn, word for word, and types what I said into that session.

## How it works

```mermaid
flowchart TD
    phone["Voice mode in the Claude phone app"] -->|"ask and instruct out loud"| conn["Claude custom connector"]
    conn --> tunnel["Public address<br/>(Cloudflare Tunnel)"]
    tunnel --> login["GitHub login<br/>only my account ID gets in"]
    login --> server

    subgraph mac["My Mac"]
        server["Voice Bridge server<br/>(listens on 127.0.0.1 only)"]
        inbox["Inbox folder"]
        outbox["Outbox folder"]
        mod["Mod inside each Claude Code session<br/>checks its inbox every 2 seconds"]
        session["Claude Code session"]
        reception["Mod in the reception session"]
        sleeping["Sleeping session"]
        transcript["Session transcript files"]

        server -->|"leaves prompts and stops as notes"| inbox
        inbox --> mod
        mod -->|"types the prompt when the session is idle"| session
        session -->|"end-of-turn summary and last reply"| outbox
        outbox -->|"read and turned into speech text"| server
        server -.->|"wake note"| reception
        reception -.->|"asks the app to wake it"| sleeping
        server -.->|"finds recent screenshots"| transcript
    end

    server -->|"text to read out and picture links"| phone
```

The server can't reach into the Claude app directly. Instead it leaves note files in `~/.claude/voice-bridge/`, and a mod running in every session's engine checks its own inbox every 2 seconds. When the session is idle, the mod enters the note's text as if the user had typed it. When the turn ends, the mod leaves the summary and last reply in the outbox. The server reads the outbox and turns it into text for the voice to read.

Voice Claude has seven tools.

| Tool | What it does |
|---|---|
| `list_sessions` | Lists sessions with their state (working, idle, asleep) and whether there is a new report |
| `get_reports` | Reads out the end-of-turn summaries each session wrote, as written |
| `get_detail` | The full last reply |
| `send_prompt` | Types my text into the chosen session. Wakes a sleeping session first |
| `new_session` | Opens a new session, optionally with a chosen model. Off by default |
| `stop_session` | Stops what the session is doing |
| `get_images` | Shows the latest screenshots left in that session, with a link to open them on the phone |

There is deliberately no tool that reads files or runs commands.

## Before you start

Please read [SECURITY.md](SECURITY.md) before installing. This tool opens a door from the outside to the Claude Code sessions on your Mac. If the lock is broken, someone else can make those sessions do whatever they are able to do.

This tool also depends on internals of the Claude app. Where the session card files live and what they look like, the transcript file format, and the features the mod uses can change with any app update, and then this tool breaks. I built and tested it with the Claude app for Mac as of late November 2026 (7.37095, engine 2.1.331).

## Requirements

A Mac with the Claude desktop app (the Code tab, in a version that supports mods), a Claude account that can add custom connectors plus the Claude app on your phone, a domain on Cloudflare, and a GitHub account. Install `uv` and `cloudflared` on the Mac.

## Setup

It takes a while, but you only do it once.

**1. Get the code**

```bash
git clone https://github.com/kimjione1206/voice-bridge.git voice-bridge
```

```bash
cd voice-bridge && uv sync
```

**2. Create a GitHub OAuth App for login**

In GitHub's Developer settings, create a new OAuth App. Set the Homepage URL to the public address you will use (for example `https://bridge.example.com`) and the Authorization callback URL to that address followed by `/auth/callback`. GitHub only accepts an address that matches the registered one exactly, so type it carefully.

**3. Fill in the secrets**

```bash
cp .env.example .env && chmod 600 .env
```

Open `.env` and fill in the five values: the GitHub app's Client ID and Client secret, a signing key (generate one with `openssl rand -hex 32`), the public address, and the numeric ID of your GitHub account. You can find the numeric ID as `id` at `https://api.github.com/users/<your GitHub username>`. Only the account with this ID gets in. The server refuses to start if any value is empty.

**4. Create the tunnel**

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

In `tunnel.yml`, replace the tunnel ID, the credentials file path and the hostname with your own.

**5. Install the mod**

```bash
./install-mod.sh
```

This copies the mod to `~/.claude/mods/voice-bridge/`. Then add `CLAUDE_CODE_PLUGIN_DIRS` under `env` in `~/.claude/settings.json` and set it to that path (if it already has other paths, join them with a colon). Quit and reopen the Claude app, and the mod runs in every Claude Code session. The mod only picks up notes while the connector is on.

**6. Create the reception session**

In the Claude app, open a new Claude Code session and rename it to `음성 접수` ("voice reception"; the spoken messages refer to it by this name). Leave its permissions at the default. This session does nothing by itself. The mod inside it runs errands on the app side for the others, such as waking a sleeping session. Find its ID with the command below and put it in the config file.

```bash
python3 -c "import json,glob,os;[print(json.load(open(p))['sessionId']) for p in glob.glob(os.path.expanduser('~/Library/Application Support/Claude/claude-code-sessions/*/*/local_*.json')) if json.load(open(p)).get('title')=='음성 접수']"
```

```bash
cp config.example.json config.json
```

Put the ID you just got into `reception` in `config.json`. `models` maps family names (fable, opus, sonnet, haiku) to the model names the app currently accepts. Update it when new models come out.

**7. Start it and add the connector**

```bash
./start.sh
```

In Claude's connector settings, add a custom connector and paste your public address followed by `/mcp`. Once you finish the GitHub login, it connects. You can choose per tool whether Claude asks before using it. I recommend setting the three tools that type text to "Needs approval".

To turn it off, run the command below. While it is off, the outside door is closed and the mod leaves notes alone.

```bash
./stop.sh
```

## Turning on new sessions

This is off by default, because a session opened by voice starts in a mode that does not ask for permissions. That is on purpose, since you can't answer permission prompts while you're away, but it is risky for the same reason.

To turn it on, open a session in the Claude app where you chose the bypass-permissions mode yourself, and ask it to create a scheduled task with no schedule. Make the task's content "Don't touch files or run commands. Reply only 'Ready' and wait for the next message." A scheduled task inherits the folder and permission mode of the session that created it. Add the task's name (the English name you gave it when creating it) to `folders` in `config.json` as `"name to call it": "task name"`, and you can open a new session by saying that name. Use one task per folder.

## Trying it out

On a voice call, try saying things like "tell me the session list", "read me the new reports", "send this to the game session: lower the jump height a bit", "show me the game session's pictures", "stop the game session". The tools that type text ask voice Claude to read the text back once and to call them only after you answer "send".

## Known gaps

All spoken texts and tool descriptions are in Korean. To use another language, change the texts in `speech.py` and `tools.py`.

If you reinstall a new version of the mod, voice prompts that a working session had received but not yet entered may be lost. When you update the mod, turn the connector off and do it while no session is working.

Stopping only keeps Claude from going further. It can't kill a command that is already running.

Whether pictures actually show during a voice call, and how many seconds the app waits for a tool, depend on the Claude app, and I haven't checked all of it. I have also seen reports that custom connectors aren't called in voice mode on iPhone.

## Tests

```bash
uv run pytest -q
```

```bash
bash mod/test.sh
```

The mod tests need the engine's type files in `mod/voice-bridge/.claude-plugin/types/`. I copied the ones the Claude app generates when it creates a mod, and they are not in this repository.

## License

MIT. Claude and Claude Code are trademarks of Anthropic. This project is not affiliated with Anthropic.
