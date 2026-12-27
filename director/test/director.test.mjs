import assert from "node:assert/strict"
import fs from "node:fs"
import os from "node:os"
import path from "node:path"
import test from "node:test"

import { buildCliInvocation } from "../src/cli-args.mjs"
import { parseModelJson } from "../src/cli-model.mjs"
import { acquireLease } from "../src/lease.mjs"
import { sanitizeTranscript } from "../src/sanitize.mjs"
import { createDirectorHost, visibleText } from "../src/session-host.mjs"
import { listenDirector } from "../src/server.mjs"
import { directorSystemPrompt } from "../src/system-prompt.mjs"

test("free writing uses the same acquisition brief as Studio without imposing a script formula", () => {
  const prompt = directorSystemPrompt()
  const skill = fs.readFileSync(new URL("../../skills/huahua-copy/SKILL.md", import.meta.url), "utf8")
  assert.ok(prompt.includes(skill.split("---")[2].trim()))
  const cases = JSON.parse(fs.readFileSync(new URL("../../skills/huahua-copy/references/cases.json", import.meta.url)))
  for (const c of cases) {
    assert.ok(prompt.includes(c.lesson) && prompt.includes(c.signal))
    if (!c.id.startsWith("N")) assert.ok(c.scene && prompt.includes(c.scene))
  }
  assert.match(prompt, /开口.*扩大曝光/)
  assert.match(prompt, /只在公开评论区接话/)
  assert.doesNotMatch(prompt, /主动私信/)
  assert.doesNotMatch(prompt, /不要反问|用肯定句|name: huahua-copy/)
})

function tempDir() {
  return fs.mkdtempSync(path.join(os.tmpdir(), "fvideo-director-"))
}

function scripted() {
  const seen = []
  return {
    seen,
    async run(input) {
      seen.push(input)
      const transcript = input.transcript || []
      const last = transcript.at(-1)
      if (last?.role === "tool") {
        return { text: `查到了：${last.text}` }
      }
      const text = [...transcript].reverse().find((message) => message.role === "user")?.text || ""
      if (text.includes("种水") || text.includes("口播规则")) {
        return { text: "翡翠口播只讲强信任，用肯定句。" }
      }
      if (text.includes("文案") && text.includes("模型")) {
        return { toolCalls: [{ name: "query_left", arguments: { topic: "copy_model" } }] }
      }
      if (text.includes("再给我跑")) {
        return { text: "要跑哪一个市场？" }
      }
      if (text.includes("生成泰国")) {
        return {
          text: "请点右侧确认卡。还没有开工。",
          toolCalls: [{
            name: "propose_dispatch",
            arguments: {
              market: "TH", count: 3, wardrobe: "random",
              ...(text.includes("骨架顺序") ? { skeleton_mode: "sequential" } : {}),
            },
          }],
        }
      }
      if (text.includes("画一张")) {
        return {
          text: "请确认这张图。",
          toolCalls: [{ name: "propose_media", arguments: { kind: "image", prompt: "翡翠手镯" } }],
        }
      }
      if (text.startsWith("记住")) {
        return { text: `记下：${text}`, thinking: "VENDOR-SIG" }
      }
      return { text: `收到：${text}` }
    },
  }
}

function fakeLeft() {
  const calls = []
  return {
    calls,
    async query(topic) {
      calls.push({ kind: "query", topic })
      if (topic === "copy_model") {
        return {
          topic,
          copy: { model_id: "grok:grok-4.6", model_name: "Grok 4.6", reasoning_effort: "high" },
        }
      }
      return { topic }
    },
    async updateSettings(body) {
      calls.push({ kind: "settings", body })
      return { ok: true, patch: { target: body.target, model_id: body.model_id }, report: "已修改" }
    },
    async dispatch(body) {
      calls.push({ kind: "dispatch", body })
      return {
        ok: true,
        queued: calls.filter((call) => call.kind === "dispatch").length > 1,
        run_id: "shj_test",
        applied: { market: body.market, region: "泰国", count: body.count, wardrobe: body.wardrobe },
      }
    },
    async getBatch() {
      calls.push({ kind: "batch" })
      return { batch: { status: "done", run_status: "DONE" } }
    },
    async editJob(runId, jobId, body) {
      calls.push({ kind: "edit_job", runId, jobId, body })
      return {
        ok: true,
        run_id: runId,
        changed: Object.keys(body),
        batch: {
          id: runId,
          status: "planned",
          jobs: [{ id: jobId, ...body }],
        },
      }
    },
  }
}

async function boot() {
  const dir = tempDir()
  const model = scripted()
  const left = fakeLeft()
  const mediaCalls = []
  const host = await createDirectorHost({
    root: dir,
    sessionDir: path.join(dir, "session"),
    runModel: (input) => model.run(input),
    left,
    media: {
      async generate(params) {
        mediaCalls.push(params)
        return { ok: true, output_path: path.join(dir, "out.png") }
      },
    },
    pollIntervalMs: 40,
    modelId: "gpt-6.2-sol",
    effort: "high",
  })
  const server = await listenDirector(host, 0)
  const port = server.address().port
  return {
    dir,
    model,
    left,
    mediaCalls,
    host,
    server,
    async api(pathname, options = {}) {
      const response = await fetch(`http://127.0.0.1:${port}${pathname}`, {
        method: options.method || "GET",
        headers: { "content-type": "application/json" },
        body: options.body ? JSON.stringify(options.body) : undefined,
      })
      const payload = await response.json()
      if (!response.ok) {
        throw new Error(payload.error || response.statusText)
      }
      return payload
    },
    async close() {
      server.close()
      await host.dispose()
    },
  }
}

test("推理档原样进入 CLI 参数，xhigh 不会降成 high", () => {
  const agy = buildCliInvocation({ modelId: "agy:claude-opus-5-5", effort: "xhigh" })
  assert.equal(agy.effort, "xhigh")
  assert.ok(agy.args.includes("claude-opus-5-5-xhigh"))
  assert.equal(agy.args.includes("claude-opus-5-5-high"), false)

  const codex = buildCliInvocation({ modelId: "gpt-6.2-sol", effort: "xhigh" })
  assert.ok(codex.args.includes('model_reasoning_effort="xhigh"'))
  assert.equal(codex.args.some((arg) => arg.includes('model_reasoning_effort="high"')), false)

  const grok = buildCliInvocation({ modelId: "grok:grok-4.7", effort: "xhigh" })
  const effortFlag = grok.args[grok.args.indexOf("--reasoning-effort") + 1]
  assert.equal(effortFlag, "xhigh")
})

test("AGY Helium 和 Grok 4.7 默认用 high，保留显式选项", () => {
  for (const modelId of ["agy:gemini-helium", "agy.helium"]) {
    const { args } = buildCliInvocation({ modelId })
    assert.equal(args[args.indexOf("--model") + 1], "gemini-helium-high")
  }
  const { args } = buildCliInvocation({ modelId: "grok.build" })
  assert.equal(args[args.indexOf("-m") + 1], "grok-4.7")
  assert.equal(args[args.indexOf("--reasoning-effort") + 1], "high")
  assert.ok(buildCliInvocation({ modelId: "grok:grok-4.6", effort: "low" }).args.includes("grok-4.6"))
})

test("换模型时去掉厂商思考签名", () => {
  const transcript = sanitizeTranscript([
    {
      role: "assistant",
      model: "old-model",
      content: [
        { type: "thinking", thinking: "VENDOR-SIG", signature: "secret" },
        { type: "text", text: "第一轮还在" },
      ],
      responseId: "resp_123",
    },
  ], "new-model")
  assert.equal(JSON.stringify(transcript).includes("VENDOR-SIG"), false)
  assert.equal(JSON.stringify(transcript).includes("resp_123"), false)
  assert.match(transcript.map((item) => item.text).join("\n"), /第一轮还在/)
})

test("纯问题不联系左侧；问文案模型只查一次", async () => {
  const app = await boot()
  try {
    const chat = await app.api("/v1/turn", { method: "POST", body: { text: "翡翠种水怎么讲才算强信任", model_id: "gpt-6.2-sol", effort: "high" } })
    assert.match(chat.messages.at(-1).text, /强信任/)
    assert.equal(app.left.calls.length, 0)

    const asked = await app.api("/v1/turn", { method: "POST", body: { text: "现在文案侧用的是什么模型" } })
    assert.equal(app.left.calls.filter((call) => call.kind === "query").length, 1)
    assert.equal(app.left.calls[0].topic, "copy_model")
    const answer = asked.messages.filter((item) => item.role === "assistant").map((item) => item.text).join("\n")
    assert.match(answer, /grok-4\.6/)
    assert.equal(answer.includes("gpt-6.2"), false)
  } finally {
    await app.close()
  }
})

test("五轮之后切换模型并使用 xhigh，上下文还在", async () => {
  const app = await boot()
  try {
    for (let index = 1; index <= 5; index += 1) {
      await app.api("/v1/turn", { method: "POST", body: { text: `记住${index}`, effort: "high" } })
    }
    const switched = await app.api("/v1/model", { method: "POST", body: { model_id: "grok:grok-4.7", effort: "xhigh" } })
    assert.equal(switched.effort, "xhigh")
    assert.equal(switched.thinking_level, "xhigh")
    await app.api("/v1/turn", { method: "POST", body: { text: "第一个数字是什么", model_id: "grok:grok-4.7", effort: "xhigh" } })
    const last = app.model.seen.at(-1)
    assert.equal(last.effort, "xhigh")
    assert.equal(last.modelId, "grok:grok-4.7")
    const blob = JSON.stringify(last.transcript)
    assert.match(blob, /记住1/)
    assert.match(blob, /记住5/)
    assert.equal(blob.includes("VENDOR-SIG"), false)
    assert.equal(app.left.calls.length, 0)
  } finally {
    await app.close()
  }
})

test("明确出片先给确认卡，确认后才按原话派单", async () => {
  const app = await boot()
  try {
    const asked = await app.api("/v1/turn", {
      method: "POST",
      body: { text: "生成泰国的视频 3 条，衣柜随机，其他都默认" },
    })
    const card = asked.messages.find((item) => item.kind === "confirm")
    assert.ok(card)
    assert.match(card.text, /排队/)
    assert.equal(app.left.calls.some((call) => call.kind === "dispatch"), false)

    await app.api("/v1/confirm", { method: "POST", body: { card_id: card.id } })
    const dispatch = app.left.calls.find((call) => call.kind === "dispatch")
    assert.deepEqual(dispatch.body, { market: "TH", count: 3, wardrobe: "random" })

    const vague = await app.api("/v1/turn", { method: "POST", body: { text: "再给我跑 3 条" } })
    assert.match(vague.messages.at(-1).text, /市场/)
    assert.equal(app.left.calls.filter((call) => call.kind === "dispatch").length, 1)
  } finally {
    await app.close()
  }
})

test("骨架轮换模式随确认卡原样派单", async () => {
  const app = await boot()
  try {
    const asked = await app.api("/v1/turn", {
      method: "POST",
      body: { text: "生成泰国视频 3 条，衣柜随机，骨架顺序轮换" },
    })
    const card = asked.messages.find((item) => item.kind === "confirm")
    assert.ok(card)
    assert.match(card.text, /骨架顺序轮换/)
    assert.equal(app.left.calls.length, 0)
    await app.api("/v1/confirm", { method: "POST", body: { card_id: card.id } })
    assert.equal(app.left.calls.find((call) => call.kind === "dispatch").body.skeleton_mode, "sequential")
  } finally {
    await app.close()
  }
})

test("单次生图走导演台自己的工具，确认前不执行", async () => {
  const app = await boot()
  try {
    const asked = await app.api("/v1/turn", { method: "POST", body: { text: "画一张翡翠手镯" } })
    const card = asked.messages.find((item) => item.kind === "confirm")
    assert.equal(app.mediaCalls.length, 0)
    assert.equal(app.left.calls.length, 0)
    await app.api("/v1/confirm", { method: "POST", body: { card_id: card.id } })
    assert.equal(app.mediaCalls.length, 1)
    assert.equal(app.mediaCalls[0].kind, "image")
    assert.equal(app.left.calls.length, 0)
  } finally {
    await app.close()
  }
})

test("重启导演台进程后对话还在", async () => {
  const dir = tempDir()
  const sessionDir = path.join(dir, "session")
  const model = scripted()
  const left = fakeLeft()
  const first = await createDirectorHost({
    root: dir,
    sessionDir,
    runModel: (input) => model.run(input),
    left,
    media: { async generate() { return { ok: true } } },
    modelId: "gpt-6.2-sol",
    effort: "high",
  })
  await first.turn("记住翡翠种水用肯定句")
  await first.dispose()

  const second = await createDirectorHost({
    root: dir,
    sessionDir,
    runModel: (input) => model.run(input),
    left,
    media: { async generate() { return { ok: true } } },
    modelId: "agy:gemini-4-neon",
    effort: "xhigh",
  })
  try {
    const messages = second.transcript().map((item) => item.text).join("\n")
    assert.match(messages, /记住翡翠种水/)
    await second.turn("还记得刚才那句吗", { modelId: "agy:gemini-4-neon", effort: "xhigh" })
    const last = model.seen.at(-1)
    assert.match(JSON.stringify(last.transcript), /记住翡翠种水/)
    assert.equal(last.effort, "xhigh")
  } finally {
    await second.dispose()
  }
})

test("同一把锁不能启动第二个导演台", () => {
  const dir = tempDir()
  const first = acquireLease(path.join(dir, "lock"))
  const second = acquireLease(path.join(dir, "lock"))
  assert.equal(first.ok, true)
  assert.equal(second.ok, false)
})

test("parseModelJson 正确解包 grok / agy 的 JSON 外壳与错误包", () => {
  const grokOut = parseModelJson(JSON.stringify({
    type: "result",
    result: '{"text":"泰国3条已准备好","toolCalls":[{"name":"propose_dispatch","arguments":{"market":"TH","count":3}}]}',
  }))
  assert.equal(grokOut.text, "泰国3条已准备好")
  assert.equal(grokOut.toolCalls.length, 1)
  assert.equal(grokOut.toolCalls[0].name, "propose_dispatch")

  const agyOut = parseModelJson(JSON.stringify({
    response: '```json\n{"text":"翡翠种水讲法","toolCalls":[]}\n```',
    denied_actions: [],
  }))
  assert.equal(agyOut.text, "翡翠种水讲法")
  assert.deepEqual(agyOut.toolCalls, [])

  assert.throws(
    () => parseModelJson(JSON.stringify({ type: "error", message: "Not signed in" })),
    /Not signed in/,
  )
})

test("导演台审核工作区任务：支持修改确认卡一键写回，也支持直接 edit_job 写回工作区", async () => {
  const dir = tempDir()
  const left = fakeLeft()
  const host = await createDirectorHost({
    root: dir,
    sessionDir: path.join(dir, "session"),
    runModel: async (input) => {
      const last = (input.transcript || []).at(-1)
      if (last?.role === "tool") {
        return { text: `处理完成：${last.text}` }
      }
      const userText = [...(input.transcript || [])].reverse().find((m) => m.role === "user")?.text || ""
      if (userText.includes("【送审工作区任务】")) {
        return {
          text: "开头可以更狠一点，我把改写方案放到确认卡了，你可以手动改也可以直接点确认。",
          toolCalls: [{
            name: "propose_job_edit",
            arguments: {
              run_id: "run_abc",
              job_id: "job_1",
              title: "新加坡姐姐挑翡翠先看这两点",
              copywriting: "新加坡的姐姐们，选翡翠手镯别光看灯下发绿，来拾花集千平米源头展厅自然光下挑，价格比专柜省一半，评论区留画册免费发你。拾花集珠宝，拾花集里，拾美好。",
              summary: "收紧开头抓停力并补足自然光信任点",
            },
          }],
        }
      }
      if (userText.includes("直接帮我改提示词")) {
        return {
          text: "好的，已直接把提示词写回工作区。",
          toolCalls: [{
            name: "edit_job",
            arguments: {
              run_id: "run_abc",
              job_id: "job_1",
              video_prompt: "【本条视频总时长：20秒】自然光实拍翡翠飘花手镯特写...",
            },
          }],
        }
      }
      return { text: "收到" }
    },
    left,
    media: { async generate() { return { ok: true } } },
    pollIntervalMs: 40,
    modelId: "gpt-6.2-sol",
    effort: "high",
  })
  try {
    // 1. Review -> proposes confirm card without mutating left yet
    const rev = await host.turn("【送审工作区任务】run_id: run_abc | job_id: job_1")
    const cardMsg = rev.messages.find((m) => m.kind === "confirm" && m.card?.kind === "job_edit")
    assert.ok(cardMsg, "应生成 job_edit 确认卡")
    assert.equal(left.calls.filter((c) => c.kind === "edit_job").length, 0)

    // 2. Clicking confirm applies editJob and returns a live job patch
    const confirmed = await host.confirm(cardMsg.card.id)
    const editCalls = left.calls.filter((c) => c.kind === "edit_job")
    assert.equal(editCalls.length, 1)
    assert.equal(editCalls[0].runId, "run_abc")
    assert.equal(editCalls[0].jobId, "job_1")
    assert.equal(editCalls[0].body.title, "新加坡姐姐挑翡翠先看这两点")
    assert.ok(confirmed.patches.some((p) => p.target === "job" && p.run_id === "run_abc"))

    // 3. Direct edit_job writes immediately without a confirm card
    const direct = await host.turn("直接帮我改提示词")
    const editCallsAfter = left.calls.filter((c) => c.kind === "edit_job")
    assert.equal(editCallsAfter.length, 2)
    assert.match(editCallsAfter[1].body.video_prompt, /自然光实拍/)
    assert.ok(direct.patches.some((p) => p.target === "job" && p.job_id === "job_1"))
  } finally {
    await host.dispose()
  }
})

test("history renders escaped review text without replaying tools or changing pasted JSON", () => {
  const text = "审核结论：口播太长。\n\n镜头 1：腕部"
  const wrapped = JSON.stringify({ text, toolCalls: [{ name: "not_executed" }] })
  assert.equal(visibleText({ role: "assistant", content: [{ type: "text", text: wrapped }] }), text)
  assert.equal(visibleText({ role: "user", content: wrapped }), wrapped)
  assert.equal(visibleText({ role: "assistant", content: '{"text":"sample"}' }), '{"text":"sample"}')
})
