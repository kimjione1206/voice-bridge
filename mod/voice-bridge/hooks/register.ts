import type { EngineInterface, Register } from 'claude-code'

// 음성 커넥터와는 자료 폴더(~/.claude/voice-bridge)의 파일로만 이야기한다.
// 쪽지함(inbox)의 쪽지를 받아 처리하고, 우편함(outbox)에 차례 끝 보고를, alive에 살아 있음 표시를 쓴다.

const MARKER = '[voice-bridge:wake]'
const TICK_MS = 2000
const ALIVE_EVERY_MS = 30_000
const ON_FRESH_MS = 30_000
const START_WAIT_MS = 10_000
const TEXT_MAX = 6000
const APP_WAIT_MS = 25_000
// 멈춘 뒤 사람이나 음성이 글을 보낼 때까지 버리는 자동 글의 출처
const AUTO_KINDS = [
  'task-notification',
  'auto-continuation',
  'scheduled-trigger',
  'peer',
  'peer-send-message',
  'coordinator',
  'observer',
  'observer-activity',
  'projects-relay',
  'channel',
]

type Held = { path: string; text: string }
type Wrap = { recap: string | null; ask: string | null; actions: string[] }
type Done = { status: string; result?: string; error?: string }

let base = ''
let busy = false
let turnId: string | undefined
let since = 0
let held: Held[] = [] // 받아 둔 글: 쪽지 경로와 글
let wrap: Wrap | undefined // 이번 차례의 요약 상자 내용
let skipReport = false
let waitingStart = false // 글을 넣고 그 차례가 시작되기를 기다리는 중
let submittedAt = 0
let ticking = false
let aliveAt = 0 // 마지막으로 alive를 쓴 시각
let stopHold = false // stop 쪽지를 처리한 뒤 자동 글을 막는 중

async function writeAlive($: EngineInterface) {
  const sid = await $.session.id()
  aliveAt = await $.clock.now()
  await $.fs.write(`${base}/alive/${sid}.json`, JSON.stringify({ at: aliveAt, busy, since }))
}

async function writeDone($: EngineInterface, path: string, done: Done) {
  await $.fs.write(path + '.done', JSON.stringify({ ...done, at: await $.clock.now() }))
}

// 앱 도구(MCP)를 부르고 결과의 글 조각을 이어 붙인다
async function callApp($: EngineInterface, server: string, tool: string, args: Record<string, unknown>): Promise<Done> {
  const r = await $.mcp.call(server, tool, args)
  const result = r.content.map(c => (c.type === 'text' ? c.text : '')).join('')
  return { status: r.isError ? 'error' : 'done', result }
}

async function handleNote($: EngineInterface, path: string) {
  let note: any
  try {
    note = JSON.parse(await $.fs.read(path, { as: 'text' }))
  } catch (err) {
    await writeDone($, path, { status: 'error', error: '쪽지를 읽지 못했어요: ' + String(err) })
    return
  }
  // 앞 쪽지에서 시간이 걸렸을 수 있으니 수명은 지금 시각으로 본다
  if (note.expires_at < (await $.clock.now())) {
    await writeDone($, path, { status: 'expired' })
    return
  }
  if (note.kind === 'prompt') {
    held.push({ path, text: String(note.text) })
    await writeDone($, path, { status: 'accepted' })
  } else if (note.kind === 'stop') {
    stopHold = true
    const dropped = held
    held = []
    for (const h of dropped) await writeDone($, h.path, { status: 'cancelled' })
    if (busy && turnId) {
      await $.turn.abort({ turnId })
      await writeDone($, path, { status: 'stopped' })
    } else {
      await writeDone($, path, { status: 'idle' })
    }
  } else if (note.kind === 'wake') {
    // 받는 대화의 모드가 신호를 버리면 앱은 20초 뒤에야 "전달하지 못했다"고 답하므로 기다리지 않고 답도 버린다.
    // 깨어났는지는 서버가 받는 대화의 alive 로 본다
    $.mcp.call('ccd_session_mgmt', 'send_message', { session_id: note.session_id, message: note.message }).catch(() => {})
    await writeDone($, path, { status: 'done', result: '보냄' })
  } else if (note.kind === 'run_task' || note.kind === 'title' || note.kind === 'model') {
    await writeDone($, path, { status: 'working' })
    let done: Done
    try {
      let call: Promise<Done>
      if (note.kind === 'run_task') call = callApp($, 'scheduled-tasks', 'run_scheduled_task', { taskId: note.taskId })
      else if (note.kind === 'title')
        call = callApp($, 'ccd_session_mgmt', 'set_session_title', { session_id: note.session_id, title: note.title })
      else call = callApp($, 'ccd_session_mgmt', 'set_session_model', { session_id: note.session_id, model: note.model })
      // 앱 도구가 답하지 않아도 다음 틱이 막히지 않게 25초까지만 기다린다(서버는 30초까지 기다리므로 모드가 먼저 끝낸다)
      const late = $.clock.sleep(APP_WAIT_MS).then((): Done => ({ status: 'error', error: '앱 도구가 25초 안에 답하지 않았어요' }))
      done = await Promise.race([call, late])
    } catch (err) {
      done = { status: 'error', error: String(err) }
    }
    await writeDone($, path, done)
  } else {
    await writeDone($, path, { status: 'error', error: '모르는 쪽지 종류예요: ' + String(note.kind) })
  }
}

// 커넥터가 켜져 있는가(on.json이 있고 그 시각이 30초 안)
async function connectorOn($: EngineInterface, now: number) {
  try {
    const onAt = JSON.parse(await $.fs.read(`${base}/on.json`, { as: 'text' })).at
    return now - onAt <= ON_FRESH_MS
  } catch {
    return false
  }
}

async function tickOnce($: EngineInterface) {
  const sid = await $.session.id()
  let now = await $.clock.now()
  if (now - aliveAt >= ALIVE_EVERY_MS) await writeAlive($)

  // 커넥터가 꺼져 있으면 새 쪽지를 건드리지 않는다. 받아 둔 글보다 먼저 보므로, 일이 끝난 직후의 stop 이 그 글을 취소할 수 있다
  if (await connectorOn($, now)) {
    const dir = `${base}/inbox/${sid}`
    let names: string[] = []
    try {
      names = (await $.fs.list(dir)).map(x => x.name)
    } catch {}
    const has = new Set(names)
    for (const name of names.filter(n => n.endsWith('.json') && !has.has(n + '.done')).sort()) {
      try {
        await handleNote($, `${dir}/${name}`)
      } catch {}
    }
  }

  // 쉬는 중이면 받아 둔 글을 하나만 넣는다. 넣은 글의 차례가 10초 안에 시작되지 않으면 기다림을 푼다.
  // 커넥터가 꺼져 있어도 넣는다: 받은 글은 지금 일이 끝나면 들어가야지, 한참 뒤 다시 켤 때 튀어나오면 안 된다
  now = await $.clock.now()
  if (waitingStart && now - submittedAt >= START_WAIT_MS) waitingStart = false
  const first = !busy && !waitingStart ? held.shift() : undefined
  if (first) {
    // 차례가 시작될 때 풀리는 약속이라 기다리지 않는다
    $.prompt.submit({ text: first.text, asUser: true }).catch(() => {})
    stopHold = false // 음성으로 보낸 글이 들어가면 멈춤 뒤 막기를 푼다(내 훅은 내 글을 듣지 못한다)
    waitingStart = true
    submittedAt = now
    await writeDone($, first.path, { status: 'submitted' })
  }
}

// 겹쳐 돌지 않게 막는다
async function tick($: EngineInterface) {
  if (ticking) return
  ticking = true
  try {
    await tickOnce($)
  } catch {
  } finally {
    ticking = false
  }
}

export const register: Register = on => {
  on('session.start', async ($, e, next) => {
    const r = await next(e)
    try {
      const home = await $.env.get('HOME')
      if (!home) return r
      base = home + '/.claude/voice-bridge'
      busy = false
      since = await $.clock.now()
      await writeAlive($)
    } catch {}
    // 자료 폴더 경로를 정하지 못했으면(HOME이 없거나 읽기가 거절됨) 틱을 시작하지 않는다
    if (!base) return r
    $.clock.every(TICK_MS, () => void tick($))
    return r
  })

  on('turn.start', async ($, e, next) => {
    const r = await next(e)
    if (e.agentId !== undefined || !base) return r
    try {
      busy = true
      turnId = e.turnId
      since = await $.clock.now()
      wrap = undefined
      waitingStart = false
      skipReport = e.text.includes(MARKER)
      await writeAlive($)
    } catch {}
    return r
  })

  // 차례 끝 요약 상자의 내용을 기억만 하고 호출은 그대로 통과시킨다
  on('tool.call', { tool: 'mcp__ccd_turn__wrap_up' }, async ($, e, next) => {
    try {
      const a = e as any
      let actions = a.actions
      if (typeof actions === 'string') actions = JSON.parse(actions)
      wrap = {
        recap: typeof a.recap === 'string' ? a.recap : null,
        ask: typeof a.ask === 'string' ? a.ask : null,
        actions: Array.isArray(actions)
          ? actions.filter((x: any) => typeof x?.label === 'string').map((x: any) => x.label as string)
          : [],
      }
    } catch {}
    return next(e)
  }).catch(($, e, next) => next(e))

  on('turn.complete', async ($, e, next) => {
    const r = await next(e)
    if (e.agentId !== undefined || !base) return r
    try {
      busy = false
      // 사람이 앱에서 멈췄으면 받아 둔 글을 모두 버린다. 다음 틱에 그 글로 새 차례가 시작되지 않게
      if (e.reason === 'aborted') {
        const dropped = held
        held = []
        for (const h of dropped) await writeDone($, h.path, { status: 'cancelled' })
      }
      const sid = await $.session.id()
      if (!skipReport)
        await $.fs.write(
          `${base}/outbox/${sid}.json`,
          JSON.stringify({
            at: await $.clock.now(),
            recap: wrap?.recap ?? null,
            ask: wrap?.ask ?? null,
            actions: wrap?.actions ?? [],
            text: String(r.text ?? '').slice(0, TEXT_MAX),
            reason: e.reason,
          }),
        )
      await writeAlive($)
    } catch {}
    return r
  })

  // 깨우기 신호(표식이 든 동료 글)는 차례를 만들지 않게 들어오는 길목에서 버린다
  on('prompt.submit', async ($, e, next) => {
    if ((e.origin.kind === 'peer' || e.origin.kind === 'peer-send-message') && e.text.includes(MARKER)) {
      // 서버가 깨어난 것을 알 수 있게, 버리기를 돌려주기 전에 살아 있음 표시를 쓴다(실패는 무시)
      if (base) await writeAlive($).catch(() => {})
      return { drop: '음성 접수가 깨웠어요' }
    }
    // 음성으로 멈춘 뒤에는 뒤에서 끝난 명령의 알림 같은 자동 글로 대화가 다시 깨지 않게 한다
    if (stopHold && AUTO_KINDS.includes(e.origin.kind))
      return { drop: '음성으로 멈춘 대화라 자동으로 이어 가지 않아요. 글을 보내면 다시 시작해요.' }
    stopHold = false
    return next(e)
  }).catch(($, e, next) => next(e))
}
