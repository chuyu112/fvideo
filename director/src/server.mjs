import http from "node:http"
import fs from "node:fs"
import path from "node:path"
import { fileURLToPath } from "node:url"

import { createHttpLeft } from "./left-client.mjs"
import { acquireLease, releaseLease } from "./lease.mjs"
import { createPythonMedia, defaultMediaPaths } from "./media.mjs"
import { createDirectorHost } from "./session-host.mjs"

const __dirname = path.dirname(fileURLToPath(import.meta.url))

function readBody(request) {
  return new Promise((resolve, reject) => {
    const chunks = []
    let size = 0
    request.on("data", (chunk) => {
      size += chunk.length
      if (size > 1_000_000) {
        reject(new Error("请求太大"))
        request.destroy()
        return
      }
      chunks.push(chunk)
    })
    request.on("end", () => {
      if (!chunks.length) {
        resolve({})
        return
      }
      try {
        resolve(JSON.parse(Buffer.concat(chunks).toString("utf8")))
      } catch {
        reject(new Error("请求不是 JSON"))
      }
    })
    request.on("error", reject)
  })
}

function send(response, status, payload) {
  const body = JSON.stringify(payload)
  response.writeHead(status, {
    "content-type": "application/json; charset=utf-8",
    "cache-control": "no-store",
  })
  response.end(body)
}

export function createDirectorServer(host) {
  return http.createServer(async (request, response) => {
    try {
      const url = new URL(request.url || "/", "http://127.0.0.1")
      if (request.method === "GET" && url.pathname === "/health") {
        send(response, 200, {
          ok: true,
          service: "fvideo-director",
          model_id: host.modelId,
          effort: host.effort,
        })
        return
      }
      if (request.method === "GET" && url.pathname === "/v1/transcript") {
        send(response, 200, host.snapshot())
        return
      }
      if (request.method === "POST" && url.pathname === "/v1/turn") {
        const body = await readBody(request)
        const text = String(body.text || "").trim()
        if (!text) {
          send(response, 400, { ok: false, error: "没有要发送的内容" })
          return
        }
        const snapshot = await host.turn(text, { modelId: body.model_id, effort: body.effort })
        send(response, 200, snapshot)
        return
      }
      if (request.method === "POST" && url.pathname === "/v1/model") {
        const body = await readBody(request)
        send(response, 200, await host.selectModel(body.model_id, body.effort))
        return
      }
      if (request.method === "POST" && url.pathname === "/v1/confirm") {
        const body = await readBody(request)
        send(response, 200, await host.confirm(String(body.card_id || "")))
        return
      }
      if (request.method === "POST" && url.pathname === "/v1/cancel") {
        const body = await readBody(request)
        send(response, 200, await host.cancel(String(body.card_id || "")))
        return
      }
      if (request.method === "DELETE" && url.pathname === "/v1/session") {
        send(response, 200, await host.reset())
        return
      }
      send(response, 404, { ok: false, error: "没有这个接口" })
    } catch (error) {
      send(response, 400, { ok: false, error: error.message || String(error) })
    }
  })
}

function argValue(name, fallback) {
  const index = process.argv.indexOf(name)
  if (index >= 0 && process.argv[index + 1]) return process.argv[index + 1]
  return fallback
}

export async function listenDirector(host, port) {
  const server = createDirectorServer(host)
  await new Promise((resolve, reject) => {
    server.once("error", reject)
    server.listen(port, "127.0.0.1", () => {
      server.off("error", reject)
      resolve()
    })
  })
  return server
}

async function main() {
  const root = path.resolve(argValue("--root", path.resolve(__dirname, "../..")))
  const port = Number(argValue("--port", process.env.FVIDEO_DIRECTOR_PORT || "18766"))
  const sessionDir = path.resolve(argValue("--session-dir", path.join(root, "workspace", "fvideo_app", "director_pi")))
  const lockDir = path.join(sessionDir, "lock")
  const lease = acquireLease(lockDir)
  if (!lease.ok) {
    console.error(`导演台已在运行，pid ${lease.pid}`)
    process.exit(0)
  }
  fs.mkdirSync(sessionDir, { recursive: true })
  const mediaPaths = defaultMediaPaths(root)
  const host = await createDirectorHost({
    root,
    sessionDir,
    left: createHttpLeft(process.env.FVIDEO_STUDIO_URL),
    media: createPythonMedia(mediaPaths),
  })
  const server = await listenDirector(host, port)
  const shutdown = () => {
    server.close()
    void host.dispose()
    releaseLease(lockDir)
    process.exit(0)
  }
  process.on("SIGTERM", shutdown)
  process.on("SIGINT", shutdown)
  console.log(`导演台监听 127.0.0.1:${port}`)
}

if (process.argv[1] && path.resolve(process.argv[1]) === fileURLToPath(import.meta.url)) {
  main().catch((error) => {
    console.error(error)
    process.exit(1)
  })
}
