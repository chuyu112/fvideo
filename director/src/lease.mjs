import fs from "node:fs"
import path from "node:path"

function pidAlive(pid) {
  if (!Number.isInteger(pid) || pid <= 1) return false
  try {
    process.kill(pid, 0)
    return true
  } catch {
    return false
  }
}

/**
 * 用独占目录保证导演台进程只有一个。
 * 上次崩溃留下的锁，在确认持有者已经不在之后才会清掉。
 */
export function acquireLease(lockDir) {
  fs.mkdirSync(path.dirname(lockDir), { recursive: true })
  const take = () => {
    fs.mkdirSync(lockDir)
    fs.writeFileSync(path.join(lockDir, "pid"), `${process.pid}\n`, "utf8")
  }
  try {
    take()
    return { ok: true, pid: process.pid }
  } catch (error) {
    if (error?.code !== "EEXIST") throw error
  }
  let existing = NaN
  try {
    existing = Number.parseInt(fs.readFileSync(path.join(lockDir, "pid"), "utf8"), 10)
  } catch {
    existing = NaN
  }
  if (pidAlive(existing)) {
    return { ok: false, pid: existing }
  }
  fs.rmSync(lockDir, { recursive: true, force: true })
  take()
  return { ok: true, pid: process.pid, replacedStalePid: existing }
}

export function releaseLease(lockDir) {
  try {
    const raw = fs.readFileSync(path.join(lockDir, "pid"), "utf8")
    if (Number.parseInt(raw, 10) !== process.pid) return
  } catch {
    return
  }
  fs.rmSync(lockDir, { recursive: true, force: true })
}
