// Fixed failure codes for host jobs. scripts/job_errors.py lists the same
// codes; a code never carries paths, hostnames, output or secrets.
const text = {
  'invalid-request': ['Malformed or stale job request; submit again.', '任务请求无效或已过期，请重新提交。'],
  interrupted: ['The host worker restarted during the job. It was not replayed.', '任务执行期间宿主进程重启，任务未重放。'],
  'installer-busy': ['Another installer operation was running on the host.', '宿主上有其他安装操作正在运行。'],
  unexpected: ['Unexpected host error; check the updater service log.', '宿主出现意外错误，请查看更新服务日志。'],
  'release-unavailable': ['Could not read the latest stable release from GitHub.', '无法从 GitHub 读取最新正式版本。'],
  'not-newest-stable': ['The requested version is no longer the newest stable upgrade.', '所请求的版本已不是最新的正式升级版本。'],
  'backup-failed': ['Could not back up the security database and key.', '无法备份安全数据库及密钥。'],
  'download-failed': ['Could not download the release.', '无法下载该版本。'],
  'version-mismatch': ['The downloaded or installed version did not match the release.', '下载或安装的版本与发布版本不一致。'],
  'install-failed': ['Installation failed; the previous version was restored.', '安装失败，已恢复之前的版本。'],
  'health-check-failed': ['The service did not pass the health check; the previous version was restored.', '服务未通过健康检查，已恢复之前的版本。'],
  'service-inactive': ['The Electerm service is not running after the job.', '任务完成后 Electerm 服务未运行。'],
  'repair-not-authorized': ['Web repair is not authorized on this host.', '此主机未授权网页修复。'],
  'repair-plan-invalid': ['The private repair plan is missing or invalid.', '私有修复计划缺失或无效。'],
  'host-config-changed': ['Host settings changed since authorization (domain, port or IP trust).', '授权后主机配置已变化（域名、端口或 IP 信任）。'],
  'helper-check-failed': ['The privileged helper refused its check; Nginx or the authorization changed.', '特权修复器检查未通过：Nginx 或授权已变化。'],
  'helper-apply-failed': ['The privileged helper could not apply the Nginx change; it was rolled back.', '特权修复器无法应用 Nginx 修改，已回滚。'],
  'env-update-failed': ['Could not update the host .env file.', '无法更新宿主 .env 文件。'],
  'service-restart-failed': ['The Electerm service did not restart.', 'Electerm 服务未能重启。'],
  'proxy-proof-failed': ['The HTTPS proxy proof check failed; changes were rolled back.', 'HTTPS 代理凭证检查失败，已回滚修改。'],
  'rollback-incomplete': ['Rollback was incomplete; inspect the host before retrying.', '回滚未完全完成，请先检查主机再重试。']
}

export const jobErrorCodes = Object.freeze(Object.keys(text))

export function jobErrorText (code, lang) {
  const entry = Object.hasOwn(text, code) ? text[code] : null
  return entry ? entry[lang === 'zh' ? 1 : 0] : ''
}
