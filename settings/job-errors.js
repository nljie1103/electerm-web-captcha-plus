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
  'proof-connect-failed': ['The change was applied, but Nginx could not be reached over HTTPS on this host; it was rolled back.', '修改已写入，但在本机无法通过 HTTPS 连接到 Nginx，已回滚。'],
  'proof-tls-failed': ['The change was applied, but the HTTPS connection to this site failed (TLS); it was rolled back. Check the site\'s certificate settings.', '修改已写入，但与该站点的 HTTPS 连接失败（TLS），已回滚。请检查站点的证书设置。'],
  'proof-timeout': ['The change was applied, but the site did not answer the HTTPS check in time; it was rolled back.', '修改已写入，但站点未在规定时间内响应 HTTPS 检查，已回滚。'],
  'proof-http-error': ['The change was applied, but the site answered the HTTPS check with an HTTP error (429 or 5xx), so the result could not be confirmed; it was rolled back. Check the site and its service, then repair again.', '修改已写入，但站点以 HTTP 错误（429 或 5xx）应答 HTTPS 检查，无法确认修复结果，已回滚。请先排查站点与服务，再重新修复。'],
  'proof-not-distinct': ['The change was applied, but the real visitor address check did not pass and it could not be confirmed that two sources are told apart; it was rolled back.', '修改已写入，但真实访客 IP 验证未通过，未能确认两个来源可以被正确区分，已回滚。'],
  'rollback-incomplete': ['The rollback was not completed, or could not be confirmed. Check Nginx, the .env file or proxy trust, and the service on the host; the next repair completes the rollback first.', '撤销未完成或无法确认。请先检查宿主上的 Nginx、代理信任设置与服务；下一次修复会先补做撤销。'],
  'helper-upgrade-required': ['The web repair helper is from an earlier release. Run authorize-repair in the host terminal once to upgrade it.', '网页修复器来自旧版本。请在主机终端运行一次 authorize-repair 完成升级。'],
  'helper-busy': ['The privileged helper was busy with another operation; try again.', '特权修复器正在执行其他操作，请稍后重试。'],
  'helper-plan-invalid': ['The privileged helper plan is missing or invalid; re-authorize in the host terminal.', '特权修复器的计划缺失或无效，请在主机终端重新授权。'],
  'helper-failed': ['The privileged helper failed unexpectedly; check the updater service log.', '特权修复器意外失败，请查看更新服务日志。'],
  'nginx-unavailable': ['Nginx is not running as authorized: it is stopped, runs in a container, or its program was replaced.', 'Nginx 未按授权时的方式运行：已停止、运行在容器内，或程序已被替换。'],
  'nginx-tree-untrusted': ['A loaded Nginx file or directory is writable by a non-root user; nothing was parsed. Fix its ownership first.', '某个已加载的 Nginx 文件或目录可被非 root 用户写入，未进行解析。请先修正其所有权。'],
  'nginx-tree-unsupported': ['The Nginx configuration uses syntax the helper does not verify (embedded Perl or a relative Lua path); repair manually.', 'Nginx 配置使用了修复器无法校验的语法（嵌入式 Perl 或相对 Lua 路径），请手动修复。'],
  'nginx-site-changed': ['The authorized Nginx site changed or no longer matches one direct HTTPS route.', '授权的 Nginx 站点已变化，或不再唯一匹配直接的 HTTPS 路由。'],
  'nginx-route-missing': ['No HTTPS site in the running Nginx configuration proxies this domain to the service. Run authorize-repair in the host terminal to see the details.', '运行中的 Nginx 配置里，没有把该域名转发到本服务的 HTTPS 站点。请在宿主终端运行 authorize-repair 查看详情。'],
  'nginx-route-shadowed': ['Two Nginx sites have the same server_name on the same port, and Nginx uses the other one. Run authorize-repair in the host terminal to see both files and lines.', '两个 Nginx 站点在同一端口使用了相同的 server_name，Nginx 实际使用的是另一个。请在宿主终端运行 authorize-repair 查看两处文件和行号。'],
  'nginx-route-unsupported': ['The site\'s location / contains something the repair cannot change safely. Run authorize-repair in the host terminal to see the directive.', '该站点的 location / 含有修复器无法安全处理的内容。请在宿主终端运行 authorize-repair 查看具体指令。'],
  'nginx-real-ip-unsafe': ['The site\'s real-IP settings would let visitors forge their address, or hide it. Run authorize-repair in the host terminal to see the directive.', '该站点的真实 IP 设置会让访客伪造地址，或无法得到访客地址。请在宿主终端运行 authorize-repair 查看具体指令。'],
  'nginx-test-failed': ['nginx -t rejected the configuration; nothing was reloaded.', 'nginx -t 未通过，未重新加载。'],
  'repair-pending': ['An earlier repair is still waiting to be undone, and was left as it is. Repair again, which completes that first, or restart the host task service.', '之前的修复仍在等待撤销，本次未作改动。请再次修复（会先补做撤销），或重启宿主任务服务。'],
  'site-edited': ['The Nginx site was edited after the repair; it was left unchanged for manual recovery.', '修复后 Nginx 站点被修改过，已保持原样以便手动恢复。']
}

export const jobErrorCodes = Object.freeze(Object.keys(text))

export function jobErrorText(code, lang) {
  const entry = Object.hasOwn(text, code) ? text[code] : null
  return entry ? entry[lang === 'zh' ? 1 : 0] : ''
}
