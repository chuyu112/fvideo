import fs from "node:fs"
import path from "node:path"

import {
  createAgentSession,
  DefaultResourceLoader,
  SessionManager,
  SettingsManager,
} from "@earendil-works/pi-coding-agent"
import { createAssistantMessageEventStream } from "@earendil-works/pi-ai"

import { piThinkingLevel } from "./cli-args.mjs"
import { runCliModel } from "./cli-model.mjs"
import { sanitizeTranscript } from "./sanitize.mjs"
import { DIRECTOR_SYSTEM_PROMPT } from "./system-prompt.mjs"
import { createDirectorTools } from "./tools.mjs"

const EMPTY_USAGE = Object.freeze({
  input: 0,
  output: 0,
  cacheRead: 0,
  cacheWrite: 0,
  totalTokens: 0,
  cost: Object.freeze({ input: 0, output: 0, cacheRead: 0, cacheWrite: 0, total: 0 }),
})

const PROVIDER = "fvideo-director"

function nowIso() {
  return new Date().toISOString()
}

function makeModel(modelId) {
  const levels = ["off", "minimal", "low", "medium", "high", "xhigh", "max"]
  return {
    id: modelId,
    name: modelId,
    api: "openai-completions",
    provider: PROVIDER,
    baseUrl: "http://127.0.0.1",
    reasoning: true,
    thinkingLevelMap: Object.fromEntries(levels.map((level) => [level, level])),
    input: ["text"],
    cost: { input: 0, output: 0, cacheRead: 0, cacheWrite: 0 },
    contextWindow: 200000,
    maxTokens: 8192,
  }
}

export function visibleText(message) {
  let text = rawText(message)
  if (message?.role !== "assistant") return text
  // Older transcripts sometimes stored the entire CLI response. Read its prose only.
  for (let depth = 0; depth < 3 && text.trimStart().startsWith("{"); depth++) {
    try {
      const envelope = JSON.parse(text)
      if (typeof envelope?.text !== "string" || !Array.isArray(envelope.toolCalls)) break
      text = envelope.text
    } catch { break }
  }
  return text
}

function rawText(message) {
  if (typeof message?.content === "string") return message.content
  if (!Array.isArray(message?.content)) return ""
  return message.content
    .filter((part) => part?.type === "text" && typeof part.text === "string")
    .map((part) => part.text)
    .join("")
    .trim()
}

export class DirectorHost {
  constructor(options) {
    this.root = options.root
    this.sessionDir = options.sessionDir
    this.agentDir = options.agentDir || path.join(this.sessionDir, "agent")
    this.runModel = options.runModel || runCliModel
    this.left = options.left
    this.media = options.media
    this.pollIntervalMs = options.pollIntervalMs ?? 2000
    this.modelId = options.modelId || "unset"
    this.effort = options.effort || "high"
    this.session = null
    this.activity = []
    this.patches = []
    this.pendingSelection = null
    this.leftCallsThisTurn = 0
    this.chain = Promise.resolve()
    this.watchers = new Set()
    this.activityPath = path.join(this.sessionDir, "activity.json")
    this.pointerPath = path.join(this.sessionDir, "current-session.txt")
  }

  async start() {
    fs.mkdirSync(this.sessionDir, { recursive: true })
    fs.mkdirSync(this.agentDir, { recursive: true })
    this.loadActivity()
    await this.openSession()
  }

  loadActivity() {
    try {
      const parsed = JSON.parse(fs.readFileSync(this.activityPath, "utf8"))
      this.activity = Array.isArray(parsed) ? parsed : []
    } catch {
      this.activity = []
    }
  }

  saveActivity() {
    fs.mkdirSync(this.sessionDir, { recursive: true })
    fs.writeFileSync(this.activityPath, JSON.stringify(this.activity, null, 2), "utf8")
  }

  enqueue(task) {
    const run = this.chain.then(task, task)
    this.chain = run.then(() => undefined, () => undefined)
    return run
  }

  assertLeftSlot(toolName) {
    if (this.leftCallsThisTurn >= 1) {
      throw new Error(`${toolName} 被拒绝：这一轮已经联系过左侧。`)
    }
    this.leftCallsThisTurn += 1
  }

  addConfirmCard({ kind, title, detail, params }) {
    const card = {
      id: `card_${Date.now().toString(36)}_${Math.random().toString(36).slice(2, 8)}`,
      kind,
      title,
      detail,
      params,
      state: "pending",
      timestamp: nowIso(),
    }
    this.activity.push({
      id: card.id,
      role: "assistant",
      kind: "confirm",
      text: detail,
      timestamp: card.timestamp,
      toolCalls: [],
      card,
    })
    this.saveActivity()
    return card
  }

  pushStatus(text, extra = {}) {
    const item = {
      id: `status_${Date.now().toString(36)}_${Math.random().toString(36).slice(2, 6)}`,
      role: "status",
      kind: "status",
      text,
      timestamp: nowIso(),
      toolCalls: [],
      card: null,
      ...extra,
    }
    this.activity.push(item)
    this.saveActivity()
    return item
  }

  updateCard(cardId, state, text) {
    const item = this.activity.find((entry) => entry.id === cardId)
    if (!item?.card) return
    item.card = { ...item.card, state }
    if (text) item.text = text
    this.saveActivity()
  }

  transcript() {
    const chat = []
    const messages = this.session?.messages || []
    messages.forEach((message, index) => {
      if (message?.role !== "user" && message?.role !== "assistant") return
      const text = visibleText(message)
      if (!text) return
      chat.push({
        id: `pi_${index}`,
        role: message.role,
        kind: "chat",
        text,
        timestamp: new Date(message.timestamp || Date.now()).toISOString(),
        toolCalls: [],
        card: null,
      })
    })
    return [...chat, ...this.activity].sort((a, b) => String(a.timestamp).localeCompare(String(b.timestamp)))
  }

  snapshot(extra = {}) {
    return {
      ok: true,
      model_id: this.modelId,
      effort: this.effort,
      thinking_level: this.session?.thinkingLevel || null,
      messages: this.transcript(),
      patches: this.patches.splice(0),
      ...extra,
    }
  }

  async openSession() {
    const model = makeModel(this.modelId)
    const thinkingLevel = piThinkingLevel(this.effort)
    let sessionManager
    const existing = fs.existsSync(this.pointerPath) ? fs.readFileSync(this.pointerPath, "utf8").trim() : ""
    if (existing && fs.existsSync(existing)) {
      sessionManager = SessionManager.open(existing, this.sessionDir, this.root)
    } else {
      sessionManager = SessionManager.create(this.root, this.sessionDir)
      const file = sessionManager.getSessionFile()
      if (file) fs.writeFileSync(this.pointerPath, `${file}\n`, "utf8")
    }
    const settingsManager = SettingsManager.inMemory({
      defaultThinkingLevel: thinkingLevel,
      steeringMode: "one-at-a-time",
      followUpMode: "one-at-a-time",
      retry: { enabled: false },
      cacheWarming: "off",
      compaction: { enabled: true, reserveTokens: 16384, keepRecentTokens: 20000 },
    })
    const resourceLoader = new DefaultResourceLoader({
      cwd: this.root,
      agentDir: this.agentDir,
      settingsManager,
      noExtensions: true,
      noSkills: true,
      noPromptTemplates: true,
      noThemes: true,
      noContextFiles: true,
      systemPrompt: DIRECTOR_SYSTEM_PROMPT,
    })
    await resourceLoader.reload()
    const runtime = this.createRuntime(model)
    const directorTools = createDirectorTools(this)
    this.directorTools = directorTools
    const { session } = await createAgentSession({
      cwd: this.root,
      agentDir: this.agentDir,
      model,
      thinkingLevel,
      modelRuntime: runtime,
      sessionManager,
      settingsManager,
      resourceLoader,
      customTools: directorTools,
      tools: directorTools.map((tool) => tool.name),
      noTools: "builtin",
    })
    this.session = session
    if (session.thinkingLevel !== thinkingLevel) {
      session.setThinkingLevel(thinkingLevel)
    }
  }

  createRuntime(initialModel) {
    let current = initialModel
    const host = this
    return {
      setCurrent(model) {
        current = model
      },
      getModel(provider, modelId) {
        return provider === PROVIDER && modelId === current.id ? current : undefined
      },
      getAvailableSnapshot() {
        return [current]
      },
      async checkAuth(provider) {
        return provider === PROVIDER ? { type: "fvideo-director" } : undefined
      },
      hasConfiguredAuth(provider) {
        return provider === PROVIDER
      },
      isUsingOAuth() {
        return false
      },
      async getAuth() {
        return undefined
      },
      registerProvider() {},
      registerNativeProvider() {},
      unregisterProvider() {},
      streamSimple(model, context) {
        const stream = createAssistantMessageEventStream()
        void host.completeModelTurn(model?.id ? model : current, context, stream)
        return stream
      },
    }
  }

  async completeModelTurn(model, context, stream) {
    try {
      const transcript = sanitizeTranscript(context?.messages || [], model.id)
      const rawTools = Array.isArray(context?.tools) && context.tools.length
        ? context.tools
        : (this.session?.agent?.state?.tools?.length
          ? this.session.agent.state.tools
          : (this.directorTools || []))
      const tools = rawTools.map((tool) => ({
        name: tool.name,
        description: tool.description || "",
      }))
      const runtimeSystemPrompt = [
        DIRECTOR_SYSTEM_PROMPT,
        "",
        "# 本轮导演台实时身份（系统注入，不要猜测）",
        `- 右侧导演台当前实际运行的模型：${this.modelId}，推理档：${this.effort}。`,
        "- 当用户问右侧导演台「你是什么模型」「你是 grok4.6 吗」等自身信息时，直接按上面实时模型与推理档如实回答（也可调用 director_self 核对）。注意这是右侧导演台自己的模型，不是左侧文案模型。",
      ].join("\n")
      const result = await this.runModel({
        modelId: this.modelId,
        effort: this.effort,
        systemPrompt: runtimeSystemPrompt,
        transcript,
        tools,
      })
      const toolCalls = Array.isArray(result?.toolCalls)
        ? result.toolCalls.slice(0, 8).map((call, index) => ({
          type: "toolCall",
          id: String(call.id || `call_${Date.now().toString(36)}_${index}`),
          name: String(call.name || ""),
          arguments: call.arguments && typeof call.arguments === "object" ? call.arguments : {},
        })).filter((call) => call.name)
        : []
      const text = String(result?.text || "").trim()
      const content = [
        ...(result?.thinking ? [{ type: "thinking", thinking: String(result.thinking) }] : []),
        ...(text ? [{ type: "text", text }] : []),
        ...toolCalls,
      ]
      if (!content.length) {
        content.push({ type: "text", text: "我这边没有形成可用回复。请再发一次。" })
      }
      const message = {
        role: "assistant",
        content,
        api: model.api,
        provider: model.provider,
        model: model.id,
        usage: { ...EMPTY_USAGE, cost: { ...EMPTY_USAGE.cost } },
        stopReason: toolCalls.length ? "toolUse" : "stop",
        timestamp: Date.now(),
      }
      stream.push({ type: "done", reason: message.stopReason, message })
      stream.end(message)
    } catch (error) {
      const message = {
        role: "assistant",
        content: [{ type: "text", text: `导演模型没有答上来：${error.message || error}` }],
        api: model.api,
        provider: model.provider,
        model: model.id,
        usage: { ...EMPTY_USAGE, cost: { ...EMPTY_USAGE.cost } },
        stopReason: "error",
        timestamp: Date.now(),
        errorMessage: String(error.message || error),
      }
      stream.push({ type: "error", reason: "error", error: message })
      stream.end(message)
    }
  }

  async applySelection(modelId, effort) {
    const nextId = String(modelId || this.modelId).trim() || this.modelId
    const nextEffort = String(effort ?? this.effort)
    const changed = nextId !== this.modelId || nextEffort !== this.effort
    this.modelId = nextId
    this.effort = nextEffort
    if (!this.session) return
    const model = makeModel(nextId)
    if (this.session.model?.id !== nextId || this.session.model?.provider !== PROVIDER) {
      await this.session.setModel(model)
    }
    const level = piThinkingLevel(nextEffort)
    if (this.session.thinkingLevel !== level) {
      this.session.setThinkingLevel(level)
    }
    return changed
  }

  async turn(text, selection = {}) {
    return this.enqueue(async () => {
      this.leftCallsThisTurn = 0
      this.patches = []
      this.pendingSelection = null
      if (selection.modelId || selection.effort) {
        await this.applySelection(selection.modelId || this.modelId, selection.effort || this.effort)
      }
      await this.session.prompt(String(text), { expandPromptTemplates: false })
      if (this.pendingSelection) {
        await this.applySelection(this.pendingSelection.modelId, this.pendingSelection.effort)
        this.pendingSelection = null
      }
      return this.snapshot()
    })
  }

  async selectModel(modelId, effort) {
    return this.enqueue(async () => {
      await this.applySelection(modelId, effort)
      return this.snapshot()
    })
  }

  async reset() {
    return this.enqueue(async () => {
      const old = this.session?.sessionManager?.getSessionFile?.()
      if (old && fs.existsSync(old)) {
        const archive = path.join(this.sessionDir, "archive")
        fs.mkdirSync(archive, { recursive: true })
        fs.copyFileSync(old, path.join(archive, path.basename(old)))
      }
      this.session?.dispose?.()
      this.session = null
      fs.rmSync(this.pointerPath, { force: true })
      this.activity = []
      this.saveActivity()
      await this.openSession()
      return this.snapshot()
    })
  }

  async confirm(cardId) {
    return this.enqueue(() => this.confirmNow(cardId))
  }

  async confirmNow(cardId) {
    const item = this.activity.find((entry) => entry.id === cardId)
    if (!item?.card) throw new Error("没有这张确认卡")
    if (item.card.state !== "pending") throw new Error("这张确认卡已经处理过")
    item.card.state = "confirmed"
    this.saveActivity()
    try {
      if (item.card.kind === "dispatch") {
        const result = await this.left.dispatch(item.card.params)
        const queued = Boolean(result.queued)
        const runId = result.run_id
        const summary = result.applied
          ? `${result.applied.region || result.applied.market} x${result.applied.count}`
          : "批次"
        this.pushStatus(
          queued
            ? `已排队：${summary}。左侧当前批次还在跑，这条不会并行开始。`
            : `已派单：${summary}。`,
          { runId },
        )
        if (runId) this.watchRun(runId, summary)
        return this.snapshot({ dispatch: result })
      }
      if (item.card.kind === "media") {
        this.pushStatus("正在做单次生成…")
        const result = await this.media.generate(item.card.params)
        const file = result.output_path || result.output_paths?.[0] || ""
        this.pushStatus(file ? `单次生成完成：${file}` : "单次生成完成。")
        await this.session.sendCustomMessage({
          customType: "task-index",
          content: [{ type: "text", text: `[系统记录: 单次${item.card.params.kind}已完成]` }],
          display: false,
        }, { triggerTurn: false })
        return this.snapshot({ media: result })
      }
      if (item.card.kind === "job_edit") {
        const { run_id: runId, job_id: jobId, patch } = item.card.params || {}
        const result = await this.left.editJob(runId, jobId, patch || {})
        const changed = Array.isArray(result.changed) && result.changed.length ? result.changed.join("、") : "内容"
        this.pushStatus(`已将导演修改写回工作区（更新：${changed}）。`, { runId })
        this.patches.push({
          target: "job",
          run_id: runId,
          job_id: jobId,
          batch: result.batch || null,
          report: `已将导演修改写入工作区（${changed}）`,
        })
        return this.snapshot({ job_edit: result })
      }
      throw new Error("未知的确认卡")
    } catch (error) {
      this.updateCard(cardId, "failed")
      this.pushStatus(`没有执行成功：${error.message || error}`)
      throw error
    }
  }

  async cancel(cardId) {
    return this.enqueue(async () => {
      this.updateCard(cardId, "cancelled", "已取消，没有扣费。")
      this.pushStatus("已取消，没有联系左侧，也没有生成。")
      return this.snapshot()
    })
  }

  watchRun(runId, summary) {
    if (this.watchers.has(runId)) return
    this.watchers.add(runId)
    const timer = setInterval(() => {
      void this.pollRun(runId, summary, timer)
    }, this.pollIntervalMs)
    if (typeof timer.unref === "function") timer.unref()
  }

  async pollRun(runId, summary, timer) {
    try {
      const payload = await this.left.getBatch(runId)
      const batch = payload.batch || payload
      const status = String(batch.status || batch.run_status || "")
      const last = [...this.activity].reverse().find((item) => item.runId === runId && item.kind === "status")
      const line = `批次 ${runId.slice(-6)}：${status || "进行中"}`
      if (!last || last.text !== line) this.pushStatus(line, { runId })
      if (["done", "failed", "planned", "cancelled"].includes(status) || ["DONE", "ESCALATED", "CANCELLED"].includes(String(batch.run_status))) {
        clearInterval(timer)
        this.watchers.delete(runId)
        const failed = status === "failed" || batch.run_status === "ESCALATED"
        const note = `[系统记录: 批次${runId.slice(-6)} ${summary} ${failed ? "已结束，有失败" : "已完成"}]`
        await this.enqueue(async () => {
          await this.session.sendCustomMessage({
            customType: "task-index",
            content: [{ type: "text", text: note }],
            display: false,
          }, { triggerTurn: false })
        })
      }
    } catch {
      // 左侧暂时连不上时，下一轮再问。不把错误堆进对话。
    }
  }

  async dispose() {
    this.session?.dispose?.()
    this.session = null
  }
}

export async function createDirectorHost(options) {
  const host = new DirectorHost(options)
  await host.start()
  return host
}
