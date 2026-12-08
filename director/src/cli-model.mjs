import { spawn } from "node:child_process"
import { accessSync, constants as fsConstants } from "node:fs"
import { mkdtemp, rm } from "node:fs/promises"
import os from "node:os"
import path from "node:path"

import { buildCliInvocation } from "./cli-args.mjs"

function enrichedPath() {
  const home = os.homedir()
  return [
    "/Applications/ChatGPT.app/Contents/Resources/codex-cli/CodexCLI.app/Contents/MacOS",
    "/Applications/ChatGPT.app/Contents/Resources/codex-cli/bin",
    path.join(home, ".grok", "bin"),
    path.join(home, ".local", "bin"),
    path.join(home, ".libtv"),
    "/opt/homebrew/bin",
    "/usr/local/bin",
    process.env.PATH || "",
  ].join(":")
}

function isExecutableFile(filePath) {
  if (!filePath) return false
  try {
    accessSync(filePath, fsConstants.X_OK)
    return true
  } catch {
    return false
  }
}

function resolveCliBinary(bin) {
  if (!bin || bin.includes(path.sep)) return bin
  const home = os.homedir()
  const candidates = []
  if (bin === "codex") {
    if (process.env.FVIDEO_CODEX_BIN) candidates.push(process.env.FVIDEO_CODEX_BIN)
    candidates.push(
      "/Applications/ChatGPT.app/Contents/Resources/codex-cli/CodexCLI.app/Contents/MacOS/codex",
      "/Applications/ChatGPT.app/Contents/Resources/codex-cli/bin/codex",
    )
  } else if (bin === "grok") {
    if (process.env.FVIDEO_GROK_BIN) candidates.push(process.env.FVIDEO_GROK_BIN)
    candidates.push(path.join(home, ".grok", "bin", "grok"))
  }
  for (const dir of enrichedPath().split(":")) {
    if (dir) candidates.push(path.join(dir, bin))
  }
  for (const candidate of candidates) {
    if (isExecutableFile(candidate)) return candidate
  }
  return bin
}

export function renderModelPrompt({ systemPrompt, transcript, tools }) {
  const toolLines = (tools || [])
    .map((tool) => `- ${tool.name}: ${tool.description || ""}`)
    .join("\n")
  const history = (transcript || [])
    .map((message) => JSON.stringify({
      role: message.role,
      text: message.text || "",
      ...(message.toolCalls ? { toolCalls: message.toolCalls } : {}),
      ...(message.toolName ? { toolName: message.toolName } : {}),
    }))
    .join("\n")
  return [
    "只输出一个 JSON 对象，不要使用 markdown。",
    '{"text":"给用户看的中文","toolCalls":[{"name":"工具名","arguments":{}}]}',
    "不调用工具时 toolCalls 用空数组。arguments 必须是对象。",
    "",
    "系统说明：",
    systemPrompt || "",
    "",
    "可用工具：",
    toolLines || "（无）",
    "",
    "对话记录（JSONL，不含任何厂商思考签名）：",
    history || "（空）",
  ].join("\n")
}

function unwrapEnvelopeText(parsed) {
  for (const key of ["result", "response", "content", "output"]) {
    const val = parsed[key]
    if (typeof val === "string" && val.trim()) return val.trim()
  }
  if (parsed.message && typeof parsed.message === "object") {
    const content = parsed.message.content
    if (typeof content === "string" && content.trim()) return content.trim()
    if (Array.isArray(content)) {
      const joined = content
        .map((part) => (typeof part === "string" ? part : part?.type === "text" ? part.text : ""))
        .filter(Boolean)
        .join("\n")
        .trim()
      if (joined) return joined
    }
  }
  return ""
}

function extractJsonObject(text) {
  try {
    const direct = JSON.parse(text)
    if (direct && typeof direct === "object") return direct
  } catch {
    // Not a bare JSON object; try markdown fence or brace slice below.
  }
  const fenced = text.match(/```(?:json)?\s*([\s\S]*?)```/i)
  const candidate = fenced ? fenced[1].trim() : text
  const start = candidate.indexOf("{")
  const end = candidate.lastIndexOf("}")
  if (start >= 0 && end > start) {
    try {
      const parsed = JSON.parse(candidate.slice(start, end + 1))
      if (parsed && typeof parsed === "object") return parsed
    } catch {
      return null
    }
  }
  return null
}

export function parseModelJson(raw) {
  const text = String(raw || "").trim()
  if (!text) return { text: "" }
  const parsed = extractJsonObject(text)
  if (parsed) {
    if (parsed.type === "error" || parsed.is_error === true || String(parsed.status || "").toUpperCase() === "ERROR") {
      const detail = String(parsed.message || parsed.error || parsed.structuredOutputError || "CLI 返回错误").trim()
      throw new Error(detail)
    }
    if (typeof parsed.text === "string" || Array.isArray(parsed.toolCalls)) {
      return {
        text: typeof parsed.text === "string" ? parsed.text : "",
        toolCalls: Array.isArray(parsed.toolCalls) ? parsed.toolCalls : [],
      }
    }
    const structured = parsed.structured_output ?? parsed.structuredOutput
    if (structured && typeof structured === "object") {
      return {
        text: typeof structured.text === "string" ? structured.text : "",
        toolCalls: Array.isArray(structured.toolCalls) ? structured.toolCalls : [],
      }
    }
    const envelopeText = unwrapEnvelopeText(parsed)
    if (envelopeText) {
      return parseModelJson(envelopeText)
    }
  }
  return { text }
}

function spawnCli(bin, args, { cwd, stdin, timeoutMs }) {
  return new Promise((resolve, reject) => {
    const resolvedBin = resolveCliBinary(bin)
    const child = spawn(resolvedBin, args, {
      cwd,
      env: { ...process.env, PATH: enrichedPath() },
      stdio: [stdin === undefined ? "ignore" : "pipe", "pipe", "pipe"],
    })
    const out = []
    const err = []
    const timer = setTimeout(() => {
      child.kill("SIGTERM")
      reject(new Error("导演模型超时"))
    }, timeoutMs)
    child.stdout.on("data", (chunk) => out.push(chunk))
    child.stderr.on("data", (chunk) => err.push(chunk))
    child.on("error", (error) => {
      clearTimeout(timer)
      reject(error)
    })
    child.on("close", (code) => {
      clearTimeout(timer)
      const text = Buffer.concat(out).toString("utf8")
      if (code !== 0 && !text.trim()) {
        reject(new Error(Buffer.concat(err).toString("utf8").slice(0, 400) || `模型进程退出 ${code}`))
        return
      }
      resolve(text)
    })
    if (stdin !== undefined) {
      child.stdin.write(stdin)
      child.stdin.end()
    }
  })
}

export async function runCliModel({ modelId, effort, systemPrompt, transcript, tools, timeoutMs = 180000 }) {
  const prompt = renderModelPrompt({ systemPrompt, transcript, tools })
  const invocation = buildCliInvocation({ modelId, effort })
  const scratch = await mkdtemp(path.join(os.tmpdir(), "fvideo-director-"))
  try {
    const [bin, ...args] = invocation.args
    const stdout = invocation.provider === "agy"
      ? await spawnCli(bin, [...args, "-p", prompt], { cwd: scratch, timeoutMs })
      : await spawnCli(bin, args, { cwd: scratch, stdin: prompt, timeoutMs })
    return parseModelJson(stdout)
  } finally {
    await rm(scratch, { recursive: true, force: true })
  }
}
