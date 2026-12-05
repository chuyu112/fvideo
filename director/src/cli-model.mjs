import { spawn } from "node:child_process"
import { mkdtemp, rm } from "node:fs/promises"
import os from "node:os"
import path from "node:path"

import { buildCliInvocation } from "./cli-args.mjs"

function enrichedPath() {
  const home = os.homedir()
  return [
    path.join(home, ".grok", "bin"),
    path.join(home, ".local", "bin"),
    path.join(home, ".libtv"),
    "/opt/homebrew/bin",
    "/usr/local/bin",
    process.env.PATH || "",
  ].join(":")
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

export function parseModelJson(raw) {
  const text = String(raw || "").trim()
  if (!text) return { text: "" }
  const fenced = text.match(/```(?:json)?\s*([\s\S]*?)```/i)
  const candidate = fenced ? fenced[1] : text
  const start = candidate.indexOf("{")
  const end = candidate.lastIndexOf("}")
  if (start >= 0 && end > start) {
    try {
      const parsed = JSON.parse(candidate.slice(start, end + 1))
      if (parsed && typeof parsed === "object") {
        const inner = typeof parsed.text === "string" || Array.isArray(parsed.toolCalls)
          ? parsed
          : (parsed.structured_output && typeof parsed.structured_output === "object"
            ? parsed.structured_output
            : parsed)
        return {
          text: typeof inner.text === "string" ? inner.text : "",
          toolCalls: Array.isArray(inner.toolCalls) ? inner.toolCalls : [],
        }
      }
    } catch {
      // 模型没有按 JSON 回答时，整段当作聊天正文。
    }
  }
  return { text }
}

function spawnCli(bin, args, { cwd, stdin, timeoutMs }) {
  return new Promise((resolve, reject) => {
    const child = spawn(bin, args, {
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
