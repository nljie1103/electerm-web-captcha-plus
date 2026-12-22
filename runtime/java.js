import { spawnSync } from 'node:child_process'
import { existsSync } from 'node:fs'
import { fileURLToPath } from 'node:url'
import { join } from 'node:path'
export const runtimeDir = fileURLToPath(new URL('../.runtime/', import.meta.url))
export const jar = fileURLToPath(new URL('./tianai-service.jar', import.meta.url))
const binary = process.platform === 'win32' ? 'java.exe' : 'java'
export const bundledJava = join(runtimeDir, 'jre', ...(process.platform === 'darwin' ? ['Contents', 'Home'] : []), 'bin', binary)
export function findJava() {
  for (const command of [bundledJava, process.env.JAVA_HOME && join(process.env.JAVA_HOME, 'bin', binary), binary].filter(Boolean)) {
    if (command !== binary && !existsSync(command)) continue
    // A cold JVM on a slow disk (after a long idle period) can take several
    // seconds just to print its version.
    const r = spawnSync(command, ['-version'], { encoding: 'utf8', timeout: 20_000, windowsHide: true })
    const version = /version "(\d+)/.exec((r.stderr || '') + (r.stdout || ''))
    if (r.status === 0 && version && Number(version[1]) >= 21) return command
  }
  return null
}
