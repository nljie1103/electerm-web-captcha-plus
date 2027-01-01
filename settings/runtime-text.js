// What the console says about the built-in Tianai service: every state and
// reason code of runtime/managed-tianai.js, runtime/java.js and
// runtime/environment.js in both languages, with what to do about it. Plain
// data, so that a test can check that no code is left without its text.

// runtime/managed-tianai.js supportState.
export const supportNames = {
  supported: ['Supported', '支持'],
  pending: ['Location being checked', '正在确认部署位置'],
  protected_environment: ['Not supported in this deployment directory; skipped', '当前部署目录不支持，已跳过'],
  restricted: ['Not selected for login', '登录未选用'],
  unavailable: ['Unavailable', '不可用'],
  permission_denied: ['Permission denied', '权限被拒绝'],
  runtime_missing: ['Java runtime missing', '缺少 Java 运行时'],
  integrity_failed: ['Integrity check failed', '完整性校验失败'],
  unknown: ['Environment not verified', '环境未确认']
}

// The runtime alone, from the management menu: the extension is not installed
// again and the service keeps running.
const rebuild = [
  'Run electerm-captcha on the host and choose Component Management → Tianai CAPTCHA Runtime → Install or Repair: it builds only the runtime again from the verified archive, without restarting the service, and leaves the owner and mode of every other file as they are.',
  '请在宿主机运行 electerm-captcha，选择“组件管理 → 天爱验证码运行时 → 安装或修复”：只用已验证的安装包重新建立运行时，不重启服务，也不改动其他文件的所有者和权限。'
]
// A file of the extension itself.
const repair = [
  'Run electerm-captcha repair on the host: it installs the same release again from its verified source.',
  '请在宿主机运行 electerm-captcha repair：它会从已验证的源码重新安装当前版本。'
]
const again = ['Tianai is started again when it is next needed.', '下次需要时会再次启动天爱。']
const restartHost = ['If it stays, restart Electerm Web and look at its log.', '如果一直出现，请重启 Electerm Web 并查看其日志。']

// code: [English, Chinese, what to do (English, Chinese) or null].
const reasons = {
  // Not selected, or the location does not allow it.
  'not-in-policy': ['no sign-in CAPTCHA uses it', '当前登录验证码未使用天爱', null],
  'environment-pending': ['the host is still recording this container; Tianai stays off until then', '宿主正在登记此容器，在此之前天爱保持关闭', ['This normally takes a few seconds and needs nothing from you.', '通常只需几秒，无需操作。']],
  'environment-protected': ['BaoTa/aaPanel regularly resets the file permissions in this directory, so the bundled Java may stop working', '宝塔会定期重设此目录的文件权限，可能导致内置 Java 无法运行', ['No repair is needed. Only a deployment outside this directory can use the built-in Tianai.', '无需修复。只有部署在此目录之外时才能使用内置天爱。']],
  'environment-unknown': ['the location could not be confirmed', '无法确认部署位置', ['Run electerm-captcha check on the host; it names the cause.', '请在宿主机运行 electerm-captcha check，它会给出原因。']],
  'environment-not-recorded': ['the host has not recorded this container', '宿主尚未登记此容器', ['Run electerm-captcha check on the host: the host agent of this deployment must be running.', '请在宿主机运行 electerm-captcha check：本部署的宿主代理必须处于运行状态。']],
  'environment-stale': ['the host record belongs to another container', '宿主记录属于其他容器', ['Run electerm-captcha check on the host: the host agent of this deployment must be running.', '请在宿主机运行 electerm-captcha check：本部署的宿主代理必须处于运行状态。']],
  'environment-unreadable': ['the host record cannot be read', '无法读取宿主记录', repair],
  'environment-error': ['the location check failed', '部署位置检查失败', restartHost],
  'path-unresolved': ['the real path of the deployment cannot be determined', '无法确定部署的真实路径', ['Check that every part of the path exists.', '请检查路径的每一级是否存在。']],
  // runtime/java.js: why no Java could run.
  'java-missing': ['Java runtime missing', '缺少 Java 运行时', rebuild],
  'java-permission-denied': ['Java cannot be executed (its permissions were changed)', 'Java 无法执行（文件权限被更改）', rebuild],
  'directory-traversal-denied': ['a directory above Java cannot be entered (its permissions were changed)', '无法进入 Java 所在的目录（目录权限被更改）', rebuild],
  'runtime-wrong-owner': ['the runtime belongs to another user than the service', '运行时属于其他用户，而不是服务的运行用户', rebuild],
  'storage-read-only': ['Java runtime missing, and the deployment is on read-only storage', '缺少 Java 运行时，且部署位于只读存储上', ['Make the storage writable or move the deployment to writable storage, then use Component Management → Tianai CAPTCHA Runtime → Install or Repair in electerm-captcha on the host.', '请将该存储改为可写，或将部署移到可写的存储，然后在宿主机运行 electerm-captcha，选择“组件管理 → 天爱验证码运行时 → 安装或修复”。']],
  'unsupported-architecture': ['Java is built for another CPU architecture', 'Java 与本机 CPU 架构不符', rebuild],
  'unsupported-version': ['Java version too old', 'Java 版本过低', ['Java 21 or later is required; without TIANAI_ALLOW_SYSTEM_JAVA=1 the bundled one is used.', '需要 Java 21 或更高版本；不设置 TIANAI_ALLOW_SYSTEM_JAVA=1 时使用内置版本。']],
  'libraries-missing': ['a system library that Java needs is missing', '缺少 Java 所需的系统库', ['Install the library named on the host (in the image for Docker), then try again.', '请在宿主机（Docker 为镜像内）安装所提示的库，然后重试。']],
  'startup-timeout': ['Java did not answer in time', 'Java 未在规定时间内响应', again],
  'startup-failed': ['Java failed to start', 'Java 启动失败', restartHost],
  'runtime-unverified': ['the integrity record of the bundled Java is missing or damaged', '内置 Java 的完整性记录缺失或已损坏', rebuild],
  'integrity-failed': ['the bundled Java differs from its verified archive', '内置 Java 与已验证的安装包不一致', rebuild],
  // runtime/managed-tianai.js: the service itself.
  'jar-checksum': ['the Tianai service file or its checksum is missing or was changed', '天爱服务文件或其校验值缺失或被修改', repair],
  'start-budget': ['too many starts within a short time', '短时间内启动次数过多', again],
  'start-backoff': ['waiting before the next start', '等待下一次启动', again],
  'startup-exit': ['Java ended while starting', 'Java 在启动过程中退出', restartHost],
  'java-unusable': ['Java could not be run', '无法运行 Java', rebuild],
  'health-unreachable': ['the started service does not answer', '服务已启动但没有响应', again],
  'health-failed': ['the started service reports a fault', '服务已启动但报告异常', again],
  'warmup-timeout': ['the first CAPTCHA took too long', '首个验证码生成超时', again],
  'warmup-failed': ['the first CAPTCHA could not be generated', '首个验证码生成失败', restartHost],
  'exited': ['the service ended unexpectedly', '服务意外退出', again],
  'stopped': ['the extension is stopping', '扩展正在停止', null]
}
export const runtimeReasons = Object.freeze(Object.keys(reasons))

const other = ['another reason', '其他原因', null]
/** The reason as [English, Chinese]. */
export const reasonText = code => (reasons[code] || other).slice(0, 2)
/** What to do about it as [English, Chinese], or null. */
export const reasonRemedy = code => (reasons[code] || other)[2]
