// Fixed failure codes for host jobs. scripts/job_errors.py lists the same
// codes; a code never carries paths, hostnames, output or secrets.
const text = {
  'invalid-request': ['Malformed or stale job request; submit again.', '任务请求无效或已过期，请重新提交。'],
  'interrupted': ['The host worker restarted during the job. It was not replayed.', '任务执行期间宿主进程重启，任务未重放。'],
  'installer-busy': ['Another installer operation was running on the host.', '宿主上有其他安装操作正在运行。'],
  'unexpected': ['Unexpected host error; check the updater service log.', '宿主出现意外错误，请查看更新服务日志。'],
  'release-unavailable': ['Could not read the latest stable release from GitHub.', '无法从 GitHub 读取最新正式版本。'],
  'not-newest-stable': ['The requested version is no longer the newest stable upgrade.', '所请求的版本已不是最新的正式升级版本。'],
  'backup-failed': ['Could not back up the security database and key.', '无法备份安全数据库及密钥。'],
  'download-failed': ['Could not download the release.', '无法下载该版本。'],
  'version-mismatch': ['The downloaded or installed version did not match the release.', '下载或安装的版本与发布版本不一致。'],
  'install-failed': ['Installation failed; the previous version was restored.', '安装失败，已恢复之前的版本。'],
  'health-check-failed': ['The service did not pass the health check; the previous version was restored.', '服务未通过健康检查，已恢复之前的版本。'],
  'service-inactive': ['The Electerm service is not running after the job.', '任务完成后 Electerm 服务未运行。'],
  'release-signature': ['The release is not signed with the trusted release key; nothing was installed.', '发布版本未通过发布密钥的签名校验，未安装任何内容。'],
  'release-integrity': ['The release tag failed its integrity checks; nothing was installed.', '发布标签未通过完整性校验，未安装任何内容。'],
  'extension-missing': ['The container is running without CAPTCHA Plus; re-register it from the host terminal.', '容器正在不带 CAPTCHA Plus 的状态下运行，请在宿主终端重新注册扩展。'],
  'update-not-authorized': ['Online update is not enabled for this deployment.', '此部署未启用在线更新。'],
  'repair-expired': ['The one-click repair authorization has expired; authorize again in the host terminal.', '一键修复授权已过期，请在宿主终端重新授权。'],
  'repair-consumed': ['The one-click repair authorization was already used; authorize again in the host terminal.', '一键修复授权已使用过，请在宿主终端重新授权。'],
  'repair-not-authorized': ['Web repair is not authorized on this host.', '此主机未授权网页修复。'],
  'repair-plan-invalid': ['The private repair plan is missing or invalid.', '私有修复计划缺失或无效。'],
  'host-config-changed': ['Host settings changed since authorization (domain, port or IP trust).', '授权后主机配置已变化（域名、端口或 IP 信任）。'],
  'helper-check-failed': ['The privileged helper refused its check; Nginx or the authorization changed.', '特权修复器检查未通过：Nginx 或授权已变化。'],
  'helper-apply-failed': ['The privileged helper could not apply the Nginx change; it was rolled back.', '特权修复器无法应用 Nginx 修改，已回滚。'],
  'env-update-failed': ['Could not update the host .env file.', '无法更新宿主 .env 文件。'],
  'service-restart-failed': ['The Electerm service did not restart.', 'Electerm 服务未能重启。'],
  'proxy-proof-failed': ['The HTTPS proxy proof check failed; changes were rolled back.', 'HTTPS 代理凭证检查失败，已回滚修改。'],
  'rollback-incomplete': ['Rollback was incomplete; inspect the host before retrying.', '回滚未完全完成，请先检查主机再重试。'],
  'helper-upgrade-required': ['The web repair helper is from an earlier release. Run authorize-repair in the host terminal once to upgrade it.', '网页修复器来自旧版本。请在主机终端运行一次 authorize-repair 完成升级。'],
  'helper-busy': ['The privileged helper was busy with another operation; try again.', '特权修复器正在执行其他操作，请稍后重试。'],
  'helper-plan-invalid': ['The privileged helper plan is missing or invalid; re-authorize in the host terminal.', '特权修复器的计划缺失或无效，请在主机终端重新授权。'],
  'helper-failed': ['The privileged helper failed unexpectedly; check the updater service log.', '特权修复器意外失败，请查看更新服务日志。'],
  'nginx-unavailable': ['nginx.service is not running as authorized (stopped, custom -c/-p, or binary replaced).', 'nginx.service 未按授权时的方式运行（已停止、使用自定义 -c/-p 或程序已替换）。'],
  'nginx-tree-untrusted': ['A loaded Nginx file or directory is writable by a non-root user; nothing was parsed. Fix its ownership first.', '某个已加载的 Nginx 文件或目录可被非 root 用户写入，未进行解析。请先修正其所有权。'],
  'nginx-tree-unsupported': ['The Nginx configuration uses syntax the helper does not verify (inline Lua, embedded Perl or wildcard directories); repair manually.', 'Nginx 配置使用了修复器无法校验的语法（内联 Lua、嵌入式 Perl 或通配目录），请手动修复。'],
  'nginx-site-changed': ['The authorized Nginx site changed or no longer matches one direct HTTPS route.', '授权的 Nginx 站点已变化，或不再唯一匹配直接的 HTTPS 路由。'],
  'nginx-test-failed': ['nginx -t rejected the configuration; nothing was reloaded.', 'nginx -t 未通过，未重新加载。'],
  'repair-pending': ['An earlier repair was interrupted and is awaiting rollback; restart the updater service.', '之前的修复被中断，正在等待回滚；请重启更新服务。'],
  'site-edited': ['The Nginx site was edited after the repair; it was left unchanged for manual recovery.', '修复后 Nginx 站点被修改过，已保持原样以便手动恢复。']
}

export const jobErrorCodes = Object.freeze(Object.keys(text))

export function jobErrorText(code, lang) {
  const entry = Object.hasOwn(text, code) ? text[code] : null
  return entry ? entry[lang === 'zh' ? 1 : 0] : ''
}
