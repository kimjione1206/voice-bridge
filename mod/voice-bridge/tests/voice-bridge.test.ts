import type { On, PromptSubmitInput } from 'claude-code'
import type { Engine } from 'claude-code/testing'
import { expect, mock, test } from 'claude-code/testing'

const HOME = '/h'
const BASE = '/h/.claude/voice-bridge'
const T0 = 1_000_000
const MARKER = '[voice-bridge:wake]'
const HOLD_TEXT = '음성으로 멈춘 대화라 자동으로 이어 가지 않아요. 글을 보내면 다시 시작해요.'
const WAKE_TEXT = '[voice-bridge:wake] 음성 접수가 보내는 깨우기 신호입니다. 답장하거나 작업하지 말고 기다리세요. 사용자의 글이 곧 따로 들어옵니다.'

// 시험의 on(...)이 엔진 노릇을 한다: 파일은 기억 속 표에 두고, 부른 내용을 모두 적어 둔다.
// home: null이면 HOME이 없는 환경, 'deny'면 env.get 자체가 거절되는 환경
function world(on: On, home: string | null | 'deny' = HOME) {
  const w = {
    sid: 'A',
    files: new Map<string, string>(),
    writes: [] as { path: string; text: string }[],
    lists: [] as string[],
    reads: [] as string[],
    submits: [] as PromptSubmitInput[],
    mcp: [] as { server: string; tool: string; args: Record<string, unknown> }[],
    mcpAnswer: { content: [{ type: 'text' as const, text: 'local_' }, { type: 'text' as const, text: 'abc' }], isError: false },
    aborts: [] as string[],
    mcpHangs: false,
    toolCalls: 0,
    writeFails: false,
    clock: mock.clock(on, { now: T0 }),
  }
  if (home === 'deny') on('env.get', () => ({ deny: '환경 변수를 읽을 수 없음' }))
  else mock.env(on, home === null ? {} : { HOME: home })
  on('session.id', () => ({ value: w.sid }))
  on('fs.read', (_, e) => {
    w.reads.push(e.path)
    const text = w.files.get(e.path)
    return text === undefined ? { deny: '파일 없음' } : { value: text }
  })
  on('fs.write', (_, e) => {
    if (w.writeFails) return { deny: '쓰기 실패' }
    w.writes.push({ path: e.path, text: e.text })
    w.files.set(e.path, e.text)
    return { value: undefined }
  })
  on('fs.list', (_, e) => {
    w.lists.push(e.path)
    const dir = e.path.replace(/\/$/, '') + '/'
    const names = [...w.files.keys()]
      .filter(p => p.startsWith(dir) && !p.slice(dir.length).includes('/'))
      .map(p => p.slice(dir.length))
    if (names.length === 0) return { deny: '폴더 없음' }
    return { value: names.map(name => ({ name, kind: 'file' as const, size: 1, mtimeMs: 0, isLink: false })) }
  })
  on('prompt.submit', (_, e) => {
    w.submits.push(e)
    return { text: e.text }
  })
  on('mcp.call', (_, e) => {
    w.mcp.push({ server: e.server, tool: e.tool, args: e.args })
    if (w.mcpHangs) return new Promise<never>(() => {})
    return { value: w.mcpAnswer }
  })
  on('turn.abort', (_, e) => {
    w.aborts.push(e.turnId)
    return { value: undefined }
  })
  on('session.start', (_, e) => ({ cwd: e.cwd }))
  on('turn.start', (_, e) => ({ turnId: e.turnId }))
  on('turn.complete', (_, e) => ({ text: e.answer }))
  on('tool.call', () => {
    w.toolCalls++
    return { result: '받음' }
  })
  return w
}

type World = ReturnType<typeof world>

// 커넥터가 켜져 있다는 표시(on.json)를 지금 시각으로 쓴다
const connectorOn = (w: World) => w.files.set(BASE + '/on.json', JSON.stringify({ pid: 1, at: w.clock.now() }))

const inbox = (w: World, name: string) => `${BASE}/inbox/${w.sid}/${name}.json`

function note(w: World, name: string, body: Record<string, unknown>, lifeMs = 30_000) {
  const at = w.clock.now()
  w.files.set(inbox(w, name), JSON.stringify({ at, expires_at: at + lifeMs, ...body }))
}

const done = (w: World, name: string) => JSON.parse(w.files.get(inbox(w, name) + '.done') ?? 'null')

const statuses = (w: World, name: string) =>
  w.writes.filter(x => x.path === inbox(w, name) + '.done').map(x => JSON.parse(x.text).status)

const doneWrites = (w: World) => w.writes.filter(x => x.path.endsWith('.done'))
const aliveWrites = (w: World) => w.writes.filter(x => x.path === `${BASE}/alive/${w.sid}.json`).map(x => JSON.parse(x.text))
const outboxWrites = (w: World) => w.writes.filter(x => x.path === `${BASE}/outbox/${w.sid}.json`).map(x => JSON.parse(x.text))

const start = ($: Engine) =>
  $.session.start({ cwd: '/', surface: 'desktop', isInteractive: true })

const complete = (turnId: string, answer: string, agentId?: string) => ({
  answer,
  durationMs: 1,
  isAborted: false,
  turnId,
  reason: 'answer' as const,
  ...(agentId === undefined ? {} : { agentId }),
})

test('꺼져 있으면 쪽지를 건드리지 않는다', async ($, on) => {
  const w = world(on)
  note(w, '1-aaaa', { kind: 'prompt', text: '안녕' })
  await start($)
  await w.clock.advance(4000)
  expect(doneWrites(w).length).toBe(0)
  expect(w.submits.length).toBe(0)

  // on.json이 있어도 30초보다 오래됐으면 꺼진 것으로 본다
  w.files.set(BASE + '/on.json', JSON.stringify({ pid: 1, at: w.clock.now() - 31_000 }))
  await w.clock.advance(4000)
  expect(doneWrites(w).length).toBe(0)
  expect(w.submits.length).toBe(0)
})

test('수명이 지난 쪽지는 expired', async ($, on) => {
  const w = world(on)
  connectorOn(w)
  note(w, '1-aaaa', { kind: 'prompt', text: '안녕' }, -1)
  await start($)
  await w.clock.advance(2000)
  expect(done(w, '1-aaaa').status).toBe('expired')
  await w.clock.advance(4000)
  expect(w.submits.length).toBe(0)
})

test('쉬는 중이면 받아서 바로 넣는다', async ($, on) => {
  const w = world(on)
  connectorOn(w)
  note(w, '1-aaaa', { kind: 'prompt', text: '안녕' })
  await start($)
  await w.clock.advance(2000)
  expect(statuses(w, '1-aaaa')[0]).toBe('accepted')
  await w.clock.advance(2000)
  expect(w.submits.length).toBe(1)
  expect(w.submits[0]?.text).toBe('안녕')
  expect(w.submits[0]?.origin).toEqual({ kind: 'plugin', name: 'voice-bridge', asUser: true })
  expect(done(w, '1-aaaa')).toEqual({ status: 'submitted', at: expect.any(Number) })
  await w.clock.advance(4000)
  expect(w.submits.length).toBe(1)
})

test('일하는 중이면 받아만 두고 차례가 끝난 뒤 넣는다', async ($, on) => {
  const w = world(on)
  connectorOn(w)
  await start($)
  await $.turn.start({ text: '일해', turnId: 't1' })
  note(w, '1-aaaa', { kind: 'prompt', text: '안녕' })
  await w.clock.advance(2000)
  expect(done(w, '1-aaaa').status).toBe('accepted')
  await w.clock.advance(4000)
  expect(w.submits.length).toBe(0)

  await $.turn.complete(complete('t1', '끝'))
  await w.clock.advance(2000)
  expect(w.submits.length).toBe(1)
  expect(w.submits[0]?.text).toBe('안녕')
  expect(done(w, '1-aaaa').status).toBe('submitted')
})

test('꺼져도 받아 둔 글은 지금 일이 끝나면 넣는다', async ($, on) => {
  const w = world(on)
  connectorOn(w)
  await start($)
  await $.turn.start({ text: '일해', turnId: 't1' })
  note(w, '1-aaaa', { kind: 'prompt', text: '안녕' })
  await w.clock.advance(2000)
  expect(done(w, '1-aaaa').status).toBe('accepted')

  w.files.delete(BASE + '/on.json')
  await $.turn.complete(complete('t1', '끝'))
  await w.clock.advance(2000)
  expect(w.submits.map(s => s.text)).toEqual(['안녕'])
  expect(done(w, '1-aaaa').status).toBe('submitted')
  await w.clock.advance(4000)
  expect(w.submits.length).toBe(1)
})

test('일이 끝난 직후의 stop 이 받아 둔 글보다 먼저다', async ($, on) => {
  const w = world(on)
  connectorOn(w)
  await start($)
  await $.turn.start({ text: '일해', turnId: 't1' })
  note(w, '1-aaaa', { kind: 'prompt', text: '안녕' })
  await w.clock.advance(2000)
  expect(done(w, '1-aaaa').status).toBe('accepted')

  await $.turn.complete(complete('t1', '끝'))
  note(w, '2-bbbb', { kind: 'stop' })
  await w.clock.advance(2000)
  expect(w.submits.length).toBe(0)
  expect(done(w, '1-aaaa').status).toBe('cancelled')
  expect(done(w, '2-bbbb').status).toBe('idle')
  connectorOn(w)
  await w.clock.advance(4000)
  expect(w.submits.length).toBe(0)
})

test('사람이 멈추면 받아 둔 글을 버린다', async ($, on) => {
  const w = world(on)
  connectorOn(w)
  await start($)
  await $.turn.start({ text: '일해', turnId: 't1' })
  note(w, '1-aaaa', { kind: 'prompt', text: '안녕' })
  await w.clock.advance(2000)
  expect(done(w, '1-aaaa').status).toBe('accepted')

  await $.turn.complete({ ...complete('t1', ''), reason: 'aborted', isAborted: true })
  expect(done(w, '1-aaaa').status).toBe('cancelled')
  connectorOn(w)
  await w.clock.advance(4000)
  expect(w.submits.length).toBe(0)
  expect(done(w, '1-aaaa').status).toBe('cancelled')
})

test('글은 한 번에 하나만 넣는다', async ($, on) => {
  const w = world(on)
  connectorOn(w)
  note(w, '1-aaaa', { kind: 'prompt', text: '하나' })
  note(w, '2-bbbb', { kind: 'prompt', text: '둘' })
  await start($)
  await w.clock.advance(2000)
  expect(w.submits.map(s => s.text)).toEqual(['하나'])
  await w.clock.advance(2000)
  expect(w.submits.map(s => s.text)).toEqual(['하나'])
  expect(done(w, '2-bbbb').status).toBe('accepted')

  // 차례가 시작되고 끝나야 다음 글이 들어간다
  await $.turn.start({ text: '하나', turnId: 't1' })
  await w.clock.advance(2000)
  expect(w.submits.length).toBe(1)
  await $.turn.complete(complete('t1', '끝'))
  await w.clock.advance(2000)
  expect(w.submits.map(s => s.text)).toEqual(['하나', '둘'])
})

test('넣은 글의 차례가 10초 안에 시작되지 않으면 기다림을 푼다', async ($, on) => {
  const w = world(on)
  connectorOn(w)
  note(w, '1-aaaa', { kind: 'prompt', text: '하나' })
  note(w, '2-bbbb', { kind: 'prompt', text: '둘' })
  await start($)
  await w.clock.advance(2000)
  await w.clock.advance(8000)
  expect(w.submits.length).toBe(1)
  connectorOn(w)
  await w.clock.advance(4000)
  expect(w.submits.map(s => s.text)).toEqual(['하나', '둘'])
})

test('stop 은 받아 둔 글을 버리고 차례를 멈춘다', async ($, on) => {
  const w = world(on)
  connectorOn(w)
  await start($)
  await $.turn.start({ text: '일해', turnId: 't1' })
  note(w, '1-aaaa', { kind: 'prompt', text: '안녕' })
  await w.clock.advance(2000)
  expect(done(w, '1-aaaa').status).toBe('accepted')

  note(w, '2-bbbb', { kind: 'stop' })
  await w.clock.advance(2000)
  expect(w.aborts).toEqual(['t1'])
  expect(done(w, '1-aaaa').status).toBe('cancelled')
  expect(done(w, '2-bbbb').status).toBe('stopped')

  await $.turn.complete({ ...complete('t1', ''), reason: 'aborted', isAborted: true })
  await w.clock.advance(4000)
  expect(w.submits.length).toBe(0)
})

test('쉬는 중의 stop 은 idle', async ($, on) => {
  const w = world(on)
  connectorOn(w)
  note(w, '1-aaaa', { kind: 'stop' })
  await start($)
  await w.clock.advance(2000)
  expect(done(w, '1-aaaa').status).toBe('idle')
  expect(w.aborts.length).toBe(0)
})

const submitAs = ($: Engine, text: string, origin: PromptSubmitInput['origin']) =>
  $.prompt.submit({ text, wait: false, origin })

test('멈춘 뒤에는 자동으로 들어오는 글을 버린다', async ($, on) => {
  const w = world(on)
  connectorOn(w)
  await start($)
  // 멈추기 전에는 자동 글도 들어간다
  await submitAs($, '알림 0', { kind: 'task-notification' })
  expect(w.submits.length).toBe(1)

  note(w, '1-aaaa', { kind: 'stop' })
  await w.clock.advance(2000)
  expect(done(w, '1-aaaa').status).toBe('idle')
  expect(await submitAs($, '명령이 끝났어요', { kind: 'task-notification' })).toEqual({ drop: HOLD_TEXT })
  expect(await submitAs($, '이어서', { kind: 'auto-continuation' })).toEqual({ drop: HOLD_TEXT })
  // 깨우기 표식은 제 규칙과 글을 먼저 따른다
  expect(await submitAs($, WAKE_TEXT, { kind: 'peer' })).toEqual({ drop: '음성 접수가 깨웠어요' })
  expect(w.submits.length).toBe(1)
})

test('멈춘 뒤 사람이 보낸 글이 오면 다시 이어 간다', async ($, on) => {
  const w = world(on)
  connectorOn(w)
  await start($)
  await $.turn.start({ text: '일해', turnId: 't1' })
  note(w, '1-aaaa', { kind: 'stop' })
  await w.clock.advance(2000)
  expect(done(w, '1-aaaa').status).toBe('stopped')
  await $.turn.complete({ ...complete('t1', ''), reason: 'aborted', isAborted: true })
  expect(await submitAs($, '명령이 끝났어요', { kind: 'task-notification' })).toEqual({ drop: HOLD_TEXT })

  await submitAs($, '다시 해 줘', { kind: 'composer' })
  await submitAs($, '명령이 끝났어요', { kind: 'task-notification' })
  expect(w.submits.map(s => s.text)).toEqual(['다시 해 줘', '명령이 끝났어요'])
})

test('멈춘 뒤 음성으로 넣은 글도 이어 간다', async ($, on) => {
  const w = world(on)
  connectorOn(w)
  note(w, '1-aaaa', { kind: 'stop' })
  await start($)
  await w.clock.advance(2000)
  expect(done(w, '1-aaaa').status).toBe('idle')

  note(w, '2-bbbb', { kind: 'prompt', text: '안녕' })
  await w.clock.advance(2000)
  expect(w.submits.map(s => s.text)).toEqual(['안녕'])
  await submitAs($, '명령이 끝났어요', { kind: 'task-notification' })
  expect(w.submits.map(s => s.text)).toEqual(['안녕', '명령이 끝났어요'])
})

test('run_task·title 은 앱 도구를 부른다', async ($, on) => {
  const w = world(on)
  connectorOn(w)
  note(w, '1-aaaa', { kind: 'run_task', taskId: 'voice-new-session' }, 120_000)
  note(w, '3-cccc', { kind: 'title', session_id: 'local_1', title: '새 제목' }, 120_000)
  await start($)
  await w.clock.advance(2000)
  expect(w.mcp).toEqual([
    { server: 'scheduled-tasks', tool: 'run_scheduled_task', args: { taskId: 'voice-new-session' } },
    { server: 'ccd_session_mgmt', tool: 'set_session_title', args: { session_id: 'local_1', title: '새 제목' } },
  ])
  for (const name of ['1-aaaa', '3-cccc']) {
    expect(statuses(w, name)).toEqual(['working', 'done'])
    expect(done(w, name)).toEqual({ status: 'done', result: 'local_abc', at: expect.any(Number) })
  }
})

test('wake 는 앱의 답을 기다리지 않는다', async ($, on) => {
  const w = world(on)
  w.mcpHangs = true
  connectorOn(w)
  note(w, '1-aaaa', { kind: 'wake', session_id: 'local_1', message: WAKE_TEXT }, 120_000)
  await start($)
  await w.clock.advance(2000)
  expect(w.mcp).toEqual([
    { server: 'ccd_session_mgmt', tool: 'send_message', args: { session_id: 'local_1', message: WAKE_TEXT } },
  ])
  expect(statuses(w, '1-aaaa')).toEqual(['done'])
  expect(done(w, '1-aaaa')).toEqual({ status: 'done', result: '보냄', at: expect.any(Number) })

  // 앱 도구가 아직 끝나지 않았어도 이어서 놓인 쪽지는 다음 틱에 처리된다
  w.mcpHangs = false
  note(w, '2-bbbb', { kind: 'title', session_id: 'local_1', title: '새 제목' }, 120_000)
  await w.clock.advance(2000)
  expect(done(w, '2-bbbb').status).toBe('done')
  expect(w.mcp.length).toBe(2)
})

test('앱 도구가 오류를 돌려주면 error', async ($, on) => {
  const w = world(on)
  w.mcpAnswer = { content: [{ type: 'text', text: '없는 작업' }], isError: true }
  connectorOn(w)
  note(w, '1-aaaa', { kind: 'run_task', taskId: 'nope' }, 120_000)
  await start($)
  await w.clock.advance(2000)
  expect(done(w, '1-aaaa').status).toBe('error')
})

test('model 은 앱 도구로 새 대화의 모델을 바꾼다', async ($, on) => {
  const w = world(on)
  const answer = 'Session local_1 (새 제목) will use "claude-opus-5-5" from its next turn on.'
  w.mcpAnswer = { content: [{ type: 'text', text: answer }], isError: false }
  connectorOn(w)
  note(w, '1-aaaa', { kind: 'model', session_id: 'local_1', model: 'claude-opus-5-5' }, 120_000)
  await start($)
  await w.clock.advance(2000)
  expect(w.mcp).toEqual([
    { server: 'ccd_session_mgmt', tool: 'set_session_model', args: { session_id: 'local_1', model: 'claude-opus-5-5' } },
  ])
  expect(statuses(w, '1-aaaa')).toEqual(['working', 'done'])
  expect(done(w, '1-aaaa')).toEqual({ status: 'done', result: answer, at: expect.any(Number) })
})

test('앱이 모르는 모델이면 model 은 error 와 그 글', async ($, on) => {
  const w = world(on)
  const answer = 'Unknown model "gpt". Available: "claude-opus-5-5", "claude-fable-5-2"'
  w.mcpAnswer = { content: [{ type: 'text', text: answer }], isError: true }
  connectorOn(w)
  note(w, '1-aaaa', { kind: 'model', session_id: 'local_1', model: 'gpt' }, 120_000)
  await start($)
  await w.clock.advance(2000)
  expect(statuses(w, '1-aaaa')).toEqual(['working', 'error'])
  expect(done(w, '1-aaaa')).toEqual({ status: 'error', result: answer, at: expect.any(Number) })
})

test('앱 도구가 25초 안에 답하지 않으면 error', async ($, on) => {
  const w = world(on)
  w.mcpHangs = true
  connectorOn(w)
  note(w, '1-aaaa', { kind: 'run_task', taskId: 'voice-new-session' }, 120_000)
  await start($)
  await w.clock.advance(2000)
  expect(done(w, '1-aaaa').status).toBe('working')
  await w.clock.advance(23_000)
  expect(done(w, '1-aaaa').status).toBe('working')
  await w.clock.advance(2000)
  expect(done(w, '1-aaaa')).toEqual({ status: 'error', error: '앱 도구가 25초 안에 답하지 않았어요', at: expect.any(Number) })

  // 그 뒤에 놓인 쪽지는 평소대로 처리된다
  connectorOn(w)
  note(w, '2-bbbb', { kind: 'prompt', text: '안녕' })
  await w.clock.advance(2000)
  expect(statuses(w, '2-bbbb')).toEqual(['accepted', 'submitted'])
  expect(w.submits.map(s => s.text)).toEqual(['안녕'])
})

test('앱 도구가 멈춘 뒤의 쪽지는 그때 시각으로 수명을 본다', async ($, on) => {
  const w = world(on)
  w.mcpHangs = true
  connectorOn(w)
  note(w, '1-aaaa', { kind: 'run_task', taskId: 'voice-new-session' }, 120_000)
  // 앱 도구가 25초 멈추는 사이에 수명(20초)이 지난다
  note(w, '2-bbbb', { kind: 'prompt', text: '안녕' }, 20_000)
  await start($)
  await w.clock.advance(28_000)
  expect(done(w, '1-aaaa').status).toBe('error')
  expect(done(w, '2-bbbb').status).toBe('expired')
  await w.clock.advance(4000)
  expect(w.submits.length).toBe(0)
})

test('모르는 종류나 깨진 쪽지는 error', async ($, on) => {
  const w = world(on)
  connectorOn(w)
  note(w, '1-aaaa', { kind: 'dance' })
  w.files.set(inbox(w, '2-bbbb'), '{깨진')
  await start($)
  await w.clock.advance(2000)
  expect(done(w, '1-aaaa').status).toBe('error')
  expect(done(w, '2-bbbb').status).toBe('error')
  expect(w.submits.length).toBe(0)
  expect(w.mcp.length).toBe(0)
})

test('차례 끝에 보고를 한 번에 쓴다', async ($, on) => {
  const w = world(on)
  await start($)
  await $.turn.start({ text: '일해', turnId: 't1' })
  await $.tool.call({
    tool: 'mcp__ccd_turn__wrap_up',
    recap: 'R',
    ask: 'Q',
    actions: '[{"label":"예"},{"action":"commit"}]',
  })
  expect(outboxWrites(w).length).toBe(0)
  await $.turn.complete(complete('t1', 'T'))
  expect(outboxWrites(w)).toEqual([
    { recap: 'R', ask: 'Q', actions: ['예'], text: 'T', reason: 'answer', at: expect.any(Number) },
  ])

  // 요약 없이 끝난 다음 차례: 앞 차례의 요약이 남지 않고, 답은 6,000자까지
  await $.turn.start({ text: '또', turnId: 't2' })
  await $.turn.complete(complete('t2', '가'.repeat(7000)))
  expect(outboxWrites(w)[1]).toEqual({
    recap: null,
    ask: null,
    actions: [],
    text: '가'.repeat(6000),
    reason: 'answer',
    at: expect.any(Number),
  })
})

test('wrap_up 은 그대로 통과한다', async ($, on) => {
  const w = world(on)
  await start($)
  const args = { tool: 'mcp__ccd_turn__wrap_up' as const, recap: 'R', ask: 'Q', actions: '[{"label":"예"}]' }
  expect(await $.tool.call(args)).toEqual({ result: '받음' })
  expect(w.toolCalls).toBe(1)

  w.writeFails = true
  expect(await $.tool.call(args)).toEqual({ result: '받음' })
  expect(w.toolCalls).toBe(2)
  await $.turn.start({ text: '일해', turnId: 't1' })
  expect(await $.tool.call(args)).toEqual({ result: '받음' })
  expect(w.toolCalls).toBe(3)
  // 보고 파일을 못 써도 차례 끝의 결과는 그대로 돌아온다
  expect(await $.turn.complete(complete('t1', 'T'))).toEqual({ text: 'T' })
})

test('하위 에이전트의 차례는 세지 않는다', async ($, on) => {
  const w = world(on)
  await start($)
  await $.turn.start({ text: '도와줘', turnId: 's1', agentId: 'a1' })
  await $.turn.complete(complete('s1', '했어요', 'a1'))
  expect(aliveWrites(w).every(a => a.busy === false)).toBe(true)
  expect(outboxWrites(w).length).toBe(0)
})

test('깨우기 신호는 차례를 만들지 않는다', async ($, on) => {
  const w = world(on)
  await start($)
  for (const kind of ['peer', 'peer-send-message'] as const) {
    const r = await $.prompt.submit({ text: WAKE_TEXT, wait: false, origin: { kind } })
    expect(r).toEqual({ drop: '음성 접수가 깨웠어요' })
  }
  expect(w.submits.length).toBe(0)

  // 표식 없는 동료 글, 내 모드가 넣은 글, 사람이 친 글은 그대로 들어간다
  await $.prompt.submit({ text: '그냥 동료 글', wait: false, origin: { kind: 'peer-send-message' } })
  await $.prompt.submit({ text: MARKER + ' 모드', wait: false, origin: { kind: 'plugin', name: 'voice-bridge', asUser: true } })
  await $.prompt.submit({ text: MARKER + ' 사람', wait: false, origin: { kind: 'composer' } })
  expect(w.submits.map(s => s.text)).toEqual(['그냥 동료 글', MARKER + ' 모드', MARKER + ' 사람'])
})

test('깨우기 차례가 돌아도 보고는 쓰지 않는다', async ($, on) => {
  const w = world(on)
  await start($)
  await $.turn.start({ text: WAKE_TEXT, turnId: 't1' })
  await $.turn.complete(complete('t1', '기다릴게요'))
  expect(outboxWrites(w).length).toBe(0)

  await $.turn.start({ text: '진짜 일', turnId: 't2' })
  await $.turn.complete(complete('t2', '했어요'))
  expect(outboxWrites(w).map(o => o.text)).toEqual(['했어요'])
})

test('살아 있음 표시', async ($, on) => {
  const w = world(on)
  await start($)
  expect(aliveWrites(w)).toEqual([{ at: T0, busy: false, since: T0 }])
  await w.clock.advance(28_000)
  expect(aliveWrites(w).length).toBe(1)
  await w.clock.advance(2000)
  expect(aliveWrites(w)).toEqual([
    { at: T0, busy: false, since: T0 },
    { at: T0 + 30_000, busy: false, since: T0 },
  ])

  // 주 차례가 시작되고 끝날 때도 쓴다
  await $.turn.start({ text: '일해', turnId: 't1' })
  expect(aliveWrites(w)[2]).toEqual({ at: T0 + 30_000, busy: true, since: T0 + 30_000 })
  await $.turn.complete(complete('t1', '끝'))
  expect(aliveWrites(w)[3]).toEqual({ at: T0 + 30_000, busy: false, since: T0 + 30_000 })
})

test('살아 있음 표시는 30초 간격을 지킨다', async ($, on) => {
  const w = world(on)
  w.mcpHangs = true
  connectorOn(w)
  await start($)
  expect(aliveWrites(w).length).toBe(1)
  // 10초째 틱에서 앱 도구가 25초 멈춘다(30초째 쓸 차례를 넘긴다)
  await w.clock.advance(8000)
  note(w, '1-aaaa', { kind: 'run_task', taskId: 'voice-new-session' }, 120_000)
  await w.clock.advance(27_000)
  expect(done(w, '1-aaaa').status).toBe('error')
  expect(aliveWrites(w).length).toBe(1)
  // 마지막으로 쓴 뒤 30초가 넘게 지났으니 그다음 틱에서 바로 쓴다
  await w.clock.advance(2000)
  expect(aliveWrites(w).length).toBe(2)
  expect(aliveWrites(w)[1]?.at).toBeGreaterThanOrEqual(T0 + 35_000)
})

test('깨우기 신호를 버릴 때 살아 있음 표시를 쓴다', async ($, on) => {
  const w = world(on)
  await start($)
  expect(aliveWrites(w).length).toBe(1)
  const r = await $.prompt.submit({ text: WAKE_TEXT, wait: false, origin: { kind: 'peer-send-message' } })
  expect(r).toEqual({ drop: '음성 접수가 깨웠어요' })
  // 버리기를 돌려주기 전에 표시를 다 쓴다
  expect(aliveWrites(w).length).toBe(2)
  expect(w.submits.length).toBe(0)
})

for (const [label, home] of [['값 없음', null], ['읽기 거절', 'deny']] as const)
  test(`HOME 을 못 읽으면 아무것도 쓰지 않는다 (${label})`, async ($, on) => {
    const w = world(on, home)
    await start($)
    await $.turn.start({ text: '일해', turnId: 't1' })
    await $.turn.complete(complete('t1', 'T'))
    await w.clock.advance(40_000)
    expect(w.writes.map(x => x.path)).toEqual([])
    expect(w.reads.length).toBe(0)
    expect(w.lists.length).toBe(0)
  })

test('대화 번호가 바뀌면 새 번호의 쪽지함을 본다', async ($, on) => {
  const w = world(on)
  connectorOn(w)
  await start($)
  await w.clock.advance(2000)
  expect(w.lists.at(-1)).toBe(`${BASE}/inbox/A`)
  w.sid = 'B'
  await w.clock.advance(2000)
  expect(w.lists.at(-1)).toBe(`${BASE}/inbox/B`)
})
