const VENDOR_KEYS = new Set([
  "signature",
  "thoughtSignature",
  "thought_signature",
  "reasoning",
  "reasoningContent",
  "reasoning_content",
  "providerData",
  "provider_data",
  "responseId",
  "response_id",
  "sessionId",
  "session_id",
  "encryptedContent",
  "encrypted_content",
])

function stripVendorFields(value) {
  if (!value || typeof value !== "object") return value
  if (Array.isArray(value)) return value.map(stripVendorFields)
  const out = {}
  for (const [key, item] of Object.entries(value)) {
    if (VENDOR_KEYS.has(key)) continue
    out[key] = stripVendorFields(item)
  }
  return out
}

function textOf(content) {
  if (typeof content === "string") return content
  if (!Array.isArray(content)) return ""
  return content
    .filter((part) => part && (part.type === "text" || part.type === "output_text") && typeof part.text === "string")
    .map((part) => part.text)
    .join("")
}

function toolCallsOf(content) {
  if (!Array.isArray(content)) return []
  return content
    .filter((part) => part?.type === "toolCall" && part.name)
    .map((part) => ({
      id: String(part.id || ""),
      name: String(part.name),
      arguments: stripVendorFields(part.arguments && typeof part.arguments === "object" ? part.arguments : {}),
    }))
}

/**
 * 交给模型的记录只保留 role / 正文 / 标准工具调用。
 * 换模型时丢掉上一家的 thinking 签名和私有会话号。
 */
export function sanitizeTranscript(messages, currentModelId) {
  const current = String(currentModelId || "")
  const out = []
  for (const message of messages || []) {
    const role = message?.role
    if (role === "user") {
      const text = textOf(message.content).trim()
      if (text) out.push({ role: "user", text })
      continue
    }
    if (role === "assistant") {
      const foreign = current && message.model && message.model !== current
      const parts = Array.isArray(message.content) ? message.content : []
      const kept = foreign
        ? parts.filter((part) => part?.type === "text" || part?.type === "toolCall")
        : parts.filter((part) => part?.type !== "thinking" && part?.type !== "redacted_thinking" && part?.type !== "reasoning")
      const text = textOf(foreign ? kept : message.content).trim()
      const toolCalls = toolCallsOf(kept.length ? kept : message.content)
      if (!text && !toolCalls.length) continue
      out.push({
        role: "assistant",
        text,
        ...(toolCalls.length ? { toolCalls } : {}),
      })
      continue
    }
    if (role === "toolResult" || role === "tool") {
      const text = textOf(message.content).trim()
      out.push({
        role: "tool",
        text,
        toolName: String(message.toolName || ""),
        toolCallId: String(message.toolCallId || ""),
      })
      continue
    }
    if (role === "custom") {
      const text = textOf(message.content).trim()
      if (text) out.push({ role: "system", text })
    }
  }
  return out
}

export function transcriptHasVendorResidue(transcript) {
  const blob = JSON.stringify(transcript)
  return /thoughtSignature|VENDOR-SIG|responseId|session_id/i.test(blob)
}
