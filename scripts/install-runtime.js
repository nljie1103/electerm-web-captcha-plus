import { existsSync, rmSync } from 'node:fs'
import { mkdir, mkdtemp, readdir, rename, rm, stat, statfs, writeFile } from 'node:fs/promises'
import { join } from 'node:path'
import { execFileSync } from 'node:child_process'
import { download, DownloadError } from './download.js'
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
// A run that was killed while it exchanged the two: the previous runtime is
// still in its directory. Other leftovers of such runs are removed.
for (const entry of await readdir(runtimeDir).catch(() => [])) {
  const left = join(runtimeDir, entry)
  if (!/^install-[A-Za-z0-9]{6}$/.test(entry) || Date.now() - (await stat(left)).mtimeMs < 3_600_000) continue
  if (!existsSync(join(runtimeDir, 'jre')) && existsSync(join(left, 'previous-jre'))) {
    await rename(join(left, 'previous-jre'), join(runtimeDir, 'jre'))
    if (!existsSync(manifestPath) && existsSync(join(left, 'previous-manifest.json'))) await rename(join(left, 'previous-manifest.json'), manifestPath)
  }
  await rm(left, { recursive: true, force: true })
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
refused.EDQUOT = refused.ENOSPC
// Why the archive is not here (sysexits: unavailable, protocol).
const kept = ['; the previous files are unchanged', '；原有文件保持不变']
const hosts = 'github.com, release-assets.githubusercontent.com'
const failures = {
  'network': [69, 'no connection to ' + hosts + '; check the network, DNS and proxy of this server, then try again', '无法连接 ' + hosts + '，请检查本服务器的网络、DNS 与代理后重试'],
  'timeout': [69, 'the download took too long or stopped; try again when the connection to ' + hosts + ' is better', '下载超时或中断，请在到 ' + hosts + ' 的网络恢复后重试'],
  'incomplete': [69, 'the archive arrived incomplete every time; try again later', '多次下载均不完整，请稍后重试'],
  'http': [69, 'the download server answered HTTP ', '下载服务器返回 HTTP '],
  'certificate': [76, 'the certificate of the download server was refused; check the clock of this server and any proxy that inspects HTTPS', '下载服务器的证书未通过校验，请检查本服务器的时间，以及是否有代理在拦截 HTTPS'],
  'redirect': [76, 'the download server sent an address that is not accepted', '下载服务器返回了不被接受的跳转地址'],
  'too-large': [76, 'the archive is larger than the released one', '下载的文件大于发布的安装包'],
  'checksum': [76, 'the archive is not the released one (checksum mismatch); nothing of it was used. Check any proxy or mirror in between', '下载的文件与发布的安装包不一致（校验值不符），未使用其任何内容，请检查中间的代理或镜像']
}
const why = error => ({ network: ['no connection', '无法连接'], timeout: ['no data for too long', '长时间没有数据'], incomplete: ['incomplete', '下载不完整'] }[error.kind] || ['HTTP ' + error.status, 'HTTP ' + error.status])
let temp
const clean = () => {
  if (temp) rmSync(temp, { recursive: true, force: true })
}
// Ended by the administrator, a closed terminal or the installer: nothing is
// left behind and the previous runtime stays.
for (const [signal, status] of [['SIGINT', 130], ['SIGTERM', 143], ['SIGHUP', 129]]) {
  process.once(signal, () => {
    clean()
    process.exit(status)
  })
}
// Whatever happens, this program ends: an unforeseen wait does not hold the
// installer for ever.
const longestMs = 20 * 60_000
setTimeout(() => {
  say('Tianai: installing Java did not finish in 20 minutes and was ended' + kept[0], '天爱：安装 Java 运行时 20 分钟内没有完成，已终止' + kept[1])
  clean()
  process.exit(75)
}, longestMs).unref()
function stop(error) {
  clean()
  if (error instanceof DownloadError) {
    const [status, en, zh] = failures[error.kind]
    const code = error.kind === 'http' ? error.status : ''
    say('Tianai: the Java runtime could not be downloaded: ' + en + code + kept[0], '天爱：Java 运行时下载失败：' + zh + code + kept[1])
    process.exit(status)
  }
  if (!Object.hasOwn(refused, error?.code)) throw error
  const [status, en, zh] = refused[error.code]
  say(en, zh)
  process.exit(status)
}
try {
  await mkdir(runtimeDir, { recursive: true, mode: 0o700 })
  temp = await mkdtemp(join(runtimeDir, 'install-'))
} catch (error) { stop(error) }
try {
  const archive = join(temp, name)
  say('Tianai: downloading the Java runtime (about 50 MB)', '天爱：正在下载 Java 运行时（约 50 MB）')
  await download({
    url: 'https://github.com/adoptium/temurin21-binaries/releases/download/jdk-21.0.13.1%2B2/' + name,
    file: archive,
    sha256: hash,
    maxBytes: 100 * 1024 * 1024,
    onRetry(error, seconds) {
      const [en, zh] = why(error)
      say('Tianai: download interrupted (' + en + '); trying again in ' + seconds + ' s', '天爱：下载中断（' + zh + '），' + seconds + ' 秒后重试')
    }
  })
  const extracted = join(temp, 'extracted')
  await mkdir(extracted)
  try {
    execFileSync('tar', ['-xf', archive, '-C', extracted], { timeout: 120000, stdio: 'inherit' })
  } catch (error) {
    // tar says "no space left" in words only.
    const { bavail, bsize } = await statfs(temp)
    throw bavail * bsize < 64 * 1024 * 1024 ? Object.assign(error, { code: 'ENOSPC' }) : error
  }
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
  stop(error)
} finally {
  await rm(temp, { recursive: true, force: true })
}
