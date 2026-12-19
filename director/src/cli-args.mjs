/**
 * 把导演台选中的模型和推理档原样交给本机 CLI。
 * 不把 xhigh 降成 high，也不把界面上的档位改写成另一家的名字。
 */

const THINKING_LEVELS = new Set(["off", "minimal", "low", "medium", "high", "xhigh", "max"])

export function providerOf(modelId) {
  const raw = String(modelId || "").trim()
  const lower = raw.toLowerCase()
  if (lower.startsWith("agy:") || lower.startsWith("agy.")) return "agy"
  if (lower.startsWith("grok:") || lower === "grok.build") return "grok"
  if (lower.startsWith("codex:")) return "codex"
  return "codex"
}

export function piThinkingLevel(effort) {
  const value = String(effort || "").trim().toLowerCase()
  if (THINKING_LEVELS.has(value)) return value
  // Pi 的枚举没有 ultra。界面值仍原样交给 CLI，这里只给 Pi 会话一个不降档的内部标签。
  if (value === "ultra") return "max"
  return "high"
}

function agySlug(modelId, effort) {
  let raw = String(modelId || "").trim()
  if (raw.toLowerCase().startsWith("agy:")) raw = raw.slice(4)
  if (raw.toLowerCase().startsWith("agy.")) raw = raw.slice(4)
  if (!raw || raw === "helium") raw = "gemini-helium"
  const effortText = String(effort || "").trim()
  if (!effortText) return raw
  if (raw.endsWith(`-${effortText}`)) return raw
  return `${raw}-${effortText}`
}

function grokSlug(modelId) {
  let raw = String(modelId || "").trim()
  if (raw.toLowerCase().startsWith("grok:")) raw = raw.slice(5)
  if (!raw || raw === "build" || raw === "grok.build") return "grok-4.7"
  return raw
}

function codexSlug(modelId) {
  const raw = String(modelId || "").trim()
  return raw.toLowerCase().startsWith("codex:") ? raw.slice(6) : raw
}

/**
 * 构造一次无会话的 CLI 参数。推理档按原文字符串写入，调用方负责不要先改写它。
 */
export function buildCliInvocation({ modelId, effort, promptPath }) {
  const provider = providerOf(modelId)
  const usesHigh = provider === "grok" || ["agy:", "agy.helium", "agy:gemini-helium"].includes(modelId)
  const exactEffort = String(effort || "").trim() || (usesHigh ? "high" : "")
  if (provider === "agy") {
    const args = ["agy", "--model", agySlug(modelId, exactEffort), "--output-format", "json"]
    if (promptPath) args.push("-p", promptPath)
    return { provider, bin: "agy", args, effort: exactEffort }
  }
  if (provider === "grok") {
    const args = [
      "grok",
      "-m",
      grokSlug(modelId),
      "--reasoning-effort",
      exactEffort,
      "--output-format",
      "json",
      "--max-turns",
      "2",
      "--no-memory",
      "--no-subagents",
      "--no-plan",
      "--disable-web-search",
      "--permission-mode",
      "dontAsk",
      "-p",
    ]
    return { provider, bin: "grok", args, effort: exactEffort }
  }
  const args = [
    "codex",
    "-a",
    "never",
    "exec",
    "--ephemeral",
    "--skip-git-repo-check",
    "--ignore-user-config",
    "--config",
    'approvals_reviewer="auto_review"',
    "-m",
    codexSlug(modelId),
    "-c",
    `model_reasoning_effort="${exactEffort}"`,
    "-s",
    "read-only",
    "-",
  ]
  return { provider, bin: "codex", args, effort: exactEffort }
}
