import { spawn } from "node:child_process"
import path from "node:path"

export function createPythonMedia({ python, script, outDir }) {
  return {
    async generate(params) {
      const args = [
        script,
        "--kind",
        String(params.kind),
        "--prompt",
        String(params.prompt),
        "--out-dir",
        outDir,
      ]
      if (params.provider) args.push("--provider", String(params.provider))
      const stdout = await new Promise((resolve, reject) => {
        const child = spawn(python, args, { stdio: ["ignore", "pipe", "pipe"] })
        const out = []
        const err = []
        child.stdout.on("data", (chunk) => out.push(chunk))
        child.stderr.on("data", (chunk) => err.push(chunk))
        child.on("error", reject)
        child.on("close", (code) => {
          const text = Buffer.concat(out).toString("utf8").trim()
          if (!text) {
            reject(new Error(Buffer.concat(err).toString("utf8").slice(0, 400) || `媒体脚本退出 ${code}`))
            return
          }
          try {
            resolve(JSON.parse(text.split("\n").at(-1)))
          } catch {
            reject(new Error(text.slice(0, 400)))
          }
        })
      })
      if (!stdout.ok) throw new Error(stdout.error || "单次生成失败")
      return stdout
    },
  }
}

export function defaultMediaPaths(root) {
  return {
    python: process.env.FVIDEO_PYTHON || path.join(root, ".venv-platform", "bin", "python"),
    script: path.join(root, "scripts", "director_media_once.py"),
    outDir: path.join(root, "workspace", "fvideo_app", "director_media"),
  }
}
