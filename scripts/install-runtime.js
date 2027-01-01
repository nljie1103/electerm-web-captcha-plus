import { createHash } from 'node:crypto'
import { createWriteStream } from 'node:fs'
import { mkdir, mkdtemp, readdir, rename, rm, writeFile } from 'node:fs/promises'
import { join } from 'node:path'
import { pipeline } from 'node:stream/promises'
import { Readable, Transform } from 'node:stream'
import { execFileSync } from 'node:child_process'
import { say } from './say.js'
import { bundledJava, createRuntimeVerifier, diagnoseCommand, findJava, manifestOf, manifestPath, runtimeDir, serviceIntact } from '../runtime/java.js'
// Idempotent: a bundled runtime that runs and matches its manifest is kept as
// it is. Otherwise the pinned, checksummed Temurin archive is installed again
// (the previous runtime is restored if the new one does not run). Nothing here
// changes the mode of an existing file: a runtime whose permissions were
// changed by another tool is replaced from the verified archive.
if (!(await serviceIntact())) {
  // Part of the extension: no Java runtime puts it right (sysexits: bad data).
  say('Tianai: its service file (runtime/tianai-service.jar) or the checksum in runtime/SHA256SUMS is missing or damaged; no Java runtime was installed. Install the same release of CAPTCHA Plus again: electerm-captcha repair', '天爱：服务文件 runtime/tianai-service.jar 或 runtime/SHA256SUMS 中的校验值缺失或已损坏，未安装 Java 运行时。请重新安装当前版本的 CAPTCHA Plus：electerm-captcha repair')
  process.exit(65)
}
const bundledReady = async () => diagnoseCommand(bundledJava).ok && (await createRuntimeVerifier()()).ok
if (await bundledReady()) {
  say('Tianai: Java runtime ready', '天爱：Java 运行时已就绪')
  process.exit(0)
}
const libc = process.platform === 'linux' && !process.report.getReport().header.glibcVersionRuntime ? 'alpine-linux' : 'linux'
const platform = process.platform === 'linux' ? libc : process.platform === 'darwin' ? 'mac' : process.platform === 'win32' ? 'windows' : 'unsupported'
const arch = { x64: 'x64', arm64: 'aarch64' }[process.arch]
const checksums = {
  'x64_linux': '18f44fab9065217f3ba61d0eef8a7b5f3c3713aa7293001b0d4ac10ede3850f0',
  'aarch64_linux': '52bc58323d9266538a6361a3cf8365fc1186dd9510d7f33f623681c4aabb7e72',
  'x64_alpine-linux': '72835f41a468ae949fc058f8ec6a73d303ca3e5ea165621e08aacb36bb537bba',
  'aarch64_alpine-linux': '0236751150c82f1ef91be8cc32a36091a95e97650285fea848f2bb82311e5da7',
  'x64_mac': '10cee6ba4cd83fd4613a3f0bb3ef9dddd68c68d5f3ccfcc7e456707c9e1eafe0',
  'aarch64_mac': '848feb1906c7de79de4f8391636042193fbd46eff86e26299506c4656f62c260',
  'x64_windows': 'e15ee1e54a5a3b38027a09cedfa87bc3348d7dd3ce50866dd3d9671d7fffc6c1'
}
const hash = checksums[arch + '_' + platform]
if (!hash) {
  if (process.env.TIANAI_ALLOW_SYSTEM_JAVA === '1' && findJava()) {
    say('Tianai: using the system Java runtime (TIANAI_ALLOW_SYSTEM_JAVA=1)', '天爱：使用系统 Java（TIANAI_ALLOW_SYSTEM_JAVA=1）')
    process.exit(0)
  }
  throw new Error('Tianai: no bundled Java runtime for this platform; install Java 21+ and set TIANAI_ALLOW_SYSTEM_JAVA=1')
}
const ext = platform === 'windows' ? 'zip' : 'tar.gz'
const name = 'OpenJDK21U-jre_' + arch + '_' + platform + '_hotspot_21.0.13.1_2.' + ext
// Why nothing can be written here, in words and as an exit status for the
// installer (sysexits: cannot create, no permission, I/O). No mode or owner
// is changed to get around it.
const refused = {
  EROFS: [73, 'Tianai: this directory is on read-only storage, so Java cannot be installed; make it writable, or move the deployment to writable storage', '天爱：此目录位于只读存储上，无法安装 Java；请改为可写，或将部署移到可写的存储'],
  EACCES: [77, 'Tianai: this directory belongs to another user, so Java cannot be installed; run the installer as the user who owns the deployment', '天爱：此目录属于其他用户，无法安装 Java；请以部署的所属用户运行安装器'],
  ENOSPC: [74, 'Tianai: no space is left for the Java runtime (about 200 MB)', '天爱：磁盘空间不足，无法安装 Java 运行时（约需 200 MB）']
}
refused.EPERM = refused.EACCES
const stop = (error) => {
  if (!Object.hasOwn(refused, error?.code)) throw error
  const [status, en, zh] = refused[error.code]
  say(en, zh)
  process.exit(status)
}
let temp
try {
  await mkdir(runtimeDir, { recursive: true, mode: 0o700 })
  temp = await mkdtemp(join(runtimeDir, 'install-'))
} catch (error) { stop(error) }
try {
  const archive = join(temp, name)
  const response = await fetch('https://github.com/adoptium/temurin21-binaries/releases/download/jdk-21.0.13.1%2B2/' + name, { signal: AbortSignal.timeout(180000) })
  if (!response.ok || !response.body) throw new Error('Java download failed: ' + response.status)
  const digest = createHash('sha256')
  let size = 0
  await pipeline(Readable.fromWeb(response.body), new Transform({ transform(chunk, enc, cb) {
    size += chunk.length
    if (size > 100 * 1024 * 1024) return cb(new Error('Runtime archive exceeds limit'))
    digest.update(chunk)
    cb(null, chunk)
  } }), createWriteStream(archive, { mode: 0o600 }))
  if (digest.digest('hex') !== hash) throw new Error('Java runtime checksum mismatch')
  const extracted = join(temp, 'extracted')
  await mkdir(extracted)
  execFileSync('tar', ['-xf', archive, '-C', extracted], { timeout: 120000, stdio: 'inherit' })
  const dirs = (await readdir(extracted, { withFileTypes: true })).filter(d => d.isDirectory())
  if (dirs.length !== 1) throw new Error('Unexpected Java archive layout')
  const manifest = await manifestOf(join(extracted, dirs[0].name))
  // Replace only the private JRE; leave system Java untouched.
  const old = join(runtimeDir, 'jre')
  const backup = join(temp, 'previous-jre')
  const previousManifest = join(temp, 'previous-manifest.json')
  let moved = false
  let movedManifest = false
  try {
    await rename(old, backup)
    moved = true
  } catch (error) { if (error.code !== 'ENOENT') throw error }
  try {
    await rename(manifestPath, previousManifest)
    movedManifest = true
  } catch (error) { if (error.code !== 'ENOENT') throw error }
  try {
    await rename(join(extracted, dirs[0].name), old)
    await writeFile(join(temp, 'manifest.json'), JSON.stringify(manifest) + '\n', { mode: 0o644 })
    await rename(join(temp, 'manifest.json'), manifestPath)
    if (!diagnoseCommand(bundledJava).ok) throw new Error('Downloaded Java runtime is not runnable (check OS libraries)')
    if (!(await createRuntimeVerifier()()).ok) throw new Error('Installed Java runtime does not match its archive')
  } catch (error) {
    await rm(old, { recursive: true, force: true })
    await rm(manifestPath, { force: true })
    if (moved) await rename(backup, old)
    if (movedManifest) await rename(previousManifest, manifestPath)
    throw error
  }
  say('Tianai: verified private Java runtime installed', '天爱：已校验并安装私有 Java 运行时')
} catch (error) {
  if (error?.code === 'ENOSPC') await rm(temp, { recursive: true, force: true })
  stop(error)
} finally { await rm(temp, { recursive: true, force: true }) }
