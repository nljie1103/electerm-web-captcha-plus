"""Chinese wording of the installer's fixed messages.

Errors and progress lines are written in English where they are raised;
text() is what an administrator sees. With CAPTCHA_PLUS_LANG=zh the
wording below replaces them; otherwise they stay as they are. {} stands for
a value (a path, a version, another message, which is translated too).
Output of other programs is never changed.

test/test_localization.py requires an entry for every fixed message, except
the internal consistency checks it names.
"""

import re
import subprocess

from . import lang
from .common import ROOT

ZH = {
    'Compose file indented with tabs': 'Compose 文件使用了制表符缩进',
    'Multi-document Compose file': 'Compose 文件包含多个文档（---）',
    'Expected one block-style services: mapping': 'services: 没有写成逐行缩进的形式',
    'Empty services mapping': 'services: 下没有服务',
    'Service {} is not a block-style mapping': '服务 {} 没有写成逐行缩进的形式',
    'Empty service': '服务没有内容',
    'Service uses YAML merge keys': '服务使用了 YAML 合并键（<<）',
    'Duplicate volumes key': '服务中有重复的 volumes',
    'volumes: is not written as a list': 'volumes: 不是列表',
    'volumes: is not a block-style sequence': 'volumes: 不是列表',
    'The security database cannot be decrypted with its key': '安全数据库无法用其密钥解密',
    'The security settings changed meanwhile; run this again': '安全设置在此期间已被修改，请重新运行',
    'The replacement CAPTCHA did not pass its own test; nothing was changed': '用于替换的验证码没有通过自检，未做任何更改',
    'The sign-in CAPTCHA could not be read; is the service running?': '无法读取登录验证码配置，请确认服务正在运行',
    'Request refused': '请求被拒绝',
    'The security settings could not be saved; nothing was changed': '无法保存安全设置，未做任何更改',
    'The CAPTCHAs in force could not be checked after the change': '更改后无法确认实际生效的验证码',
    'Specify --provider': '请指定 --provider',
    'Cannot determine the service of this deployment': '无法确定此部署的服务',
    'The installed release cannot do this yet; upgrade CAPTCHA Plus first': '已安装的版本尚不支持此操作，请先升级 CAPTCHA Plus',
    'Not a CAPTCHA of the sign-in of this deployment': '该平台不是此部署的登录验证码',
    'The sign-in has no CAPTCHA; there is nothing to replace': '当前登录没有启用验证码，无需更换',
    'The sign-in page does not offer the new CAPTCHA': '登录页没有提供新的验证码',
    'Putting the previous sign-in CAPTCHA back...': '正在恢复原来的登录验证码……',
    # Deployment and prerequisites
    'Install first.': '请先安装 CAPTCHA Plus。',
    'CAPTCHA Plus is not installed in this deployment': '此部署没有安装 CAPTCHA Plus',
    'Installation directory exists and is not managed.': '安装目录已存在，且不是由本安装器创建的。',
    'Unmanaged extension directory exists.': '扩展目录已存在，且不是由本安装器创建的。',
    'No installer-managed extension to unregister.': '没有由本安装器安装的扩展可以注销。',
    'No installer-managed extension to remove.': '没有由本安装器安装的扩展可以移除。',
    'No installer-managed extension.': '没有由本安装器安装的扩展。',
    'No installer-managed Docker extension.': '没有由本安装器安装的 Docker 扩展。',
    'Refusing to overwrite an unmanaged installation: {}': '拒绝覆盖不是由本安装器创建的安装：{}',
    'Installer-managed extension required': '需要由本安装器安装的扩展',
    'Cannot uniquely detect Electerm Web. Specify --host /path/to/electerm-web.': '无法唯一确定 Electerm Web 的位置，请用 --host /path/to/electerm-web 指定。',
    'Not a compatible Electerm Web source directory: {}': '不是兼容的 Electerm Web 源码目录：{}',
    'Node.js 24 or newer is required for source installation.': '源码部署需要 Node.js 24 或更新版本。',
    'npm is required.': '需要 npm。',
    'node not found': '找不到 node',
    'Set ENABLE_AUTH=1 and SERVER_PASS in host .env, or use --auth-configured for externally supplied settings.': '请在宿主 .env 中设置 ENABLE_AUTH=1 与 SERVER_PASS；若由外部提供，请使用 --auth-configured。',
    'PUBLIC_ORIGIN must be empty or a canonical HTTPS origin without a path or trailing slash.': 'PUBLIC_ORIGIN 必须留空，或为不带路径和末尾斜杠的 HTTPS 来源地址。',
    'Specify --systemd UNIT (or stop the host and pass --stopped)': '请用 --systemd 指定服务名（或先停止宿主并使用 --stopped）',
    'Stop the host first and pass --stopped, or specify --systemd UNIT.': '请先停止宿主并使用 --stopped，或用 --systemd 指定服务名。',
    'Specify a systemd .service unit name.': '请指定以 .service 结尾的 systemd 服务名。',
    'Extension must be in a separate directory outside the host.': '扩展必须安装在宿主目录之外的单独目录中。',
    'Refusing a symlink installation path.': '安装路径不能是符号链接。',
    'Refusing symlink installer paths.': '安装器使用的路径不能是符号链接。',
    'Existing custom config.js preserved; merge the extension manually.': '已保留现有的自定义 config.js，请手动合并扩展。',
    'Extension build missing.': '扩展构建结果不完整。',
    'Backup retention must be between 1 and 20.': '备份保留数量必须在 1 到 20 之间。',
    'Use an exact release tag, e.g. v0.5.6.': '请使用完整版本号，例如 v0.14.2。',
    'Use an exact release tag, e.g. v0.10.0.': '请使用完整版本号，例如 v0.14.2。',
    'No release tags found in {}': '在 {} 中没有找到正式版本',
    'Could not list releases from GitHub (network required): {}': '无法从 GitHub 获取版本列表（需要网络）：{}',
    'Could not download {} from GitHub: it took too long; check the network of this server and try again': '从 GitHub 下载 {} 超时，请检查本服务器的网络后重试',
    'Could not download {} from GitHub: the connection failed three times; check the network, DNS and proxy of this server and try again': '从 GitHub 下载 {} 时连续三次连接失败，请检查本服务器的网络、DNS 与代理后重试',
    'Could not download {} from GitHub: this release does not exist or the server was refused; check the version, the clock of this server and its proxy': '无法从 GitHub 下载 {}：该版本不存在，或服务器校验未通过。请检查版本号、本服务器的时间与代理',
    'Could not download {} from GitHub (network required): {}': '无法从 GitHub 下载 {}（需要网络）：{}',
    'Another installer operation is active.': '另一个安装器操作正在执行。',
    'Waiting for another operation on this deployment (installer or persistence guard) to finish...': '正在等待此部署的另一个操作（安装器或持久化保护）完成……',
    'The service did not start with CAPTCHA Plus': '服务没有在加载 CAPTCHA Plus 的情况下启动',
    'Updated service did not pass the local HTTP health check': '更新后的服务没有通过本机 HTTP 健康检查',
    'Rollback could not stop the candidate service; inspect host before retrying.': '回滚时无法停止候选服务，请先检查宿主再重试。',
    'Warning: the startup guard {} is missing or outdated; run the installer once in a terminal to install it.': '警告：启动保护 {} 缺失或已过时，请在终端运行一次升级以安装。',
    'The startup guard ({}) needs root; run the installer once in a terminal': '启动保护（{}）需要 root 权限，请在终端运行一次安装器',
    'Unexpected file at {}': '{} 处有意外的文件',
    'Existing custom drop-in preserved: {}': '已保留现有的自定义 systemd 配置：{}',
    'Unsupported systemd argument': '不支持的 systemd 参数',
    'Specify a path.': '请输入路径。',
    'Input closed; no automatic confirmation.': '输入已关闭，不会自动确认。',
    'Choose 1, 2, 3 or 0.': '请输入 1、2、3 或 0。',
    'Host:': '宿主：',
    'Extension version:': '扩展版本：',
    'Startup guard:': '启动保护：',
    'Compose registration:': 'Compose 注册：',
    # Docker
    'Install Docker Engine and Compose first.': '请先安装 Docker Engine 与 Compose。',
    'Compose file or container not found.': '找不到 Compose 文件或容器。',
    'Cannot uniquely detect a Compose file. Specify --compose-file.': '无法唯一确定 Compose 文件，请用 --compose-file 指定。',
    'Use either --container or --compose-file': '--container 与 --compose-file 只能使用其一',
    'Cannot uniquely detect the official Electerm Web service. Specify --service.': '无法唯一确定官方 Electerm Web 服务，请用 --service 指定。',
    'Selected service must use the official zxdong262/electerm-web image.': '所选服务必须使用官方镜像 zxdong262/electerm-web。',
    'Unsupported service name.': '不支持的服务名。',
    'Custom image build/command/entrypoint requires manual integration.': '使用了自定义镜像构建、command 或 entrypoint，需要手动集成。',
    'Custom working directory requires manual integration.': '使用了自定义工作目录，需要手动集成。',
    'Official Compose service must set ENABLE_AUTH=1 and SERVER_PASS.': '官方 Compose 服务必须设置 ENABLE_AUTH=1 与 SERVER_PASS。',
    'For automatic installation, DB_PATH must be /home/electerm/data.': '自动安装要求 DB_PATH 为 /home/electerm/data。',
    'Existing custom CAPTCHA_SETTINGS_DIR requires manual integration.': '已有自定义的 CAPTCHA_SETTINGS_DIR，需要手动集成。',
    'A persistent writable data volume at /home/electerm/data is required.': '需要在 /home/electerm/data 挂载可写的持久数据卷。',
    'Custom Compose config/secret mounts require manual integration.': '使用了 Compose configs 或 secrets，需要手动集成。',
    'Existing mount conflicts with extension registration; use manual integration.': '现有挂载与扩展冲突，需要手动集成。',
    'Multiple replicas are not supported.': '不支持多个副本。',
    'Cannot determine the container user': '无法确定容器用户',
    'No container to manage': '没有可以管理的容器',
    'Compose configuration differs from the existing container; reconcile before proceeding.': 'Compose 配置与现有容器不一致，请先按配置重建容器。',
    'The image tag has changed since deployment; reconcile it before installing.': '镜像标签在部署后已指向另一个镜像，请先更新容器或固定镜像。',
    'Unmanaged or modified Compose override exists; preserve it for manual integration.': '存在非本安装器创建或被修改的 Compose 覆盖文件，已保留，需要手动集成。',
    'The CAPTCHA Plus mounts in {} were edited; restore or remove them first': '{} 中的 CAPTCHA Plus 挂载被修改过，请先还原或删除这些行',
    'The CAPTCHA Plus mounts in {} were edited; remove them manually': '{} 中的 CAPTCHA Plus 挂载被修改过，请手动删除这些行',
    'The CAPTCHA Plus mounts in the Compose file were edited; remove them manually': 'Compose 文件中的 CAPTCHA Plus 挂载被修改过，请手动删除这些行',
    'Cannot rewrite {} with its owner kept; run the installer as root': '无法在保持所有者的前提下改写 {}，请以 root 运行安装器',
    'The Compose edit would change more than the CAPTCHA Plus mounts ({}); register manually': '自动修改会影响 CAPTCHA Plus 挂载以外的内容（{}），请手动注册',
    'Manage a standalone container as root': '管理独立容器需要 root 权限',
    'Unsupported container name': '不支持的容器名',
    'No container named {}': '没有名为 {} 的容器',
    'Invalid container record: {}': '容器记录无效：{}',
    'This container belongs to a Compose project; use --compose-file {}': '该容器属于一个 Compose 项目，请使用 --compose-file {}',
    'The container was started with --rm: Docker would delete it, and any anonymous volume, when it stops. Run it again without --rm first.': '该容器以 --rm 启动，停止时 Docker 会删除它及其匿名卷。请先去掉 --rm 重新运行。',
    'The container must use the official zxdong262/electerm-web image by name': '容器必须使用官方镜像 zxdong262/electerm-web',
    'A local Docker socket is required (DOCKER_HOST)': '需要本机的 Docker 套接字（DOCKER_HOST）',
    'Container {} did not become ready': '容器 {} 没有就绪',
    'Container {} did not start': '容器 {} 没有启动',
    'Docker did not answer': 'Docker 没有响应',
    'Docker: {}': 'Docker：{}',
    'Expected one running Compose service': '需要且只能有一个正在运行的服务容器',
    'Cannot identify the Compose project name': '无法确定 Compose 项目名',
    'Multiple Compose projects use this file; specify --project-name explicitly.': '有多个 Compose 项目使用此文件，请用 --project-name 指定。',
    'The container settings must be in {}': '容器的安全设置必须位于 {}',
    'Unsupported container user': '不支持的容器用户',
    'Root-owned private directory required: {}': '目录必须归 root 所有且他人不可写：{}',
    'New deployment directory must not exist; no existing files are overwritten.': '新部署目录必须不存在；不会覆盖任何现有文件。',
    'Port must be 1024–65535.': '端口必须在 1024 到 65535 之间。',
    'Use an exact HTTPS origin without a path or trailing slash.': '请输入不带路径和末尾斜杠的 HTTPS 地址。',
    'Another host agent already manages Compose project {} service {} from {} ({}). Docker keeps one container for them, so only one deployment may manage it: uninstall the one that is no longer used (install.sh docker uninstall --compose-file {}), or stop its agent (systemctl disable --now {}), then run this again.': '另一个宿主代理已在管理 Compose 项目 {} 的服务 {}（来自 {}，{}）。同一项目与服务在 Docker 中只有一个容器，因此只能由一个部署管理：请卸载不再使用的部署（install.sh docker uninstall --compose-file {}），或停用它的代理（systemctl disable --now {}），然后重试。',
    'Host agent: an inactive agent of the same project remains:': '宿主代理：同一项目仍留有一个未运行的代理：',
    'Existing custom host agent unit preserved': '已保留现有的自定义宿主代理服务',
    'The Docker host agent is installed as root': '安装 Docker 宿主代理需要 root 权限',
    'systemd is required for the host agent': '宿主代理需要 systemd',
    'Host agent started but did not produce a fresh heartbeat': '宿主代理已启动，但没有产生新的心跳',
    'Host agent: a job is running; its refresh is deferred.': '宿主代理：有任务正在执行，稍后再载入新版本。',
    'Host agent: {}': '宿主代理：{}',
    '{} changes root-owned host configuration; run it as root (for example with sudo)': '{} 会修改归 root 所有的宿主配置，请以 root 运行（例如使用 sudo）',
    'Install CAPTCHA Plus into this Compose service first': '请先在此服务中安装 CAPTCHA Plus',
    'CAPTCHA Plus is not registered in {}; run "install.sh docker upgrade" first': 'CAPTCHA Plus 没有注册在 {} 中，请先运行升级',
    'The container runs without CAPTCHA Plus; run "install.sh docker upgrade" first': '容器正在不带 CAPTCHA Plus 的状态下运行，请先运行升级',
    'Publish the container only on 127.0.0.1 (for example 127.0.0.1:5577:5577) so Nginx is the only public route': '请只在 127.0.0.1 发布容器端口（例如 127.0.0.1:5577:5577），让 Nginx 成为唯一的公开入口',
    'Container port {} is not published on the host': '容器端口 {} 没有发布到宿主',
    'The container network has no IPv4 gateway': '容器网络没有 IPv4 网关',
    'The container is attached to several Docker networks and its default gateway is on none of them': '容器连接了多个 Docker 网络，但默认网关不在其中任何一个',
    'The Compose file sets {}; remove them to let repair manage proxy trust': 'Compose 文件中设置了 {}，请先删除，再由修复功能管理代理信任',
    'Interrupted with Ctrl+C': '已用 Ctrl+C 中断',
    'A new deployment is created with Docker': '只能以 Docker 方式创建新部署',
    'Unsupported operation for a standalone container: {}': '独立容器不支持此操作：{}',
    # systemd, sudo and the host task service
    'systemctl not found; stop manually and use --stopped.': '找不到 systemctl，请手动停止服务并使用 --stopped。',
    'sudo not found; stop manually and use --stopped.': '找不到 sudo，请手动停止服务并使用 --stopped。',
    'systemctl and sudo are required': '需要 systemctl 与 sudo',
    'systemd and sudo are required for boot-time updater registration': '宿主任务服务需要 systemd 与 sudo',
    'visudo is required': '需要 visudo',
    'Service authorization expired': '服务授权已失效',
    'Noninteractive service authorization unavailable; run the installer on the host to authorize updates.': '没有免交互的服务授权，请在宿主终端运行安装器完成授权。',
    'Automatic updater needs a systemd-managed source host': '需要由 systemd 管理的源码部署',
    'Automatic updater requires a non-root Linux deployment user': '需要以非 root 的 Linux 部署用户运行',
    'Host service must run as the installer user and match the source directory': '宿主服务必须以当前用户运行，并与源码目录一致',
    'Host service must be running': '宿主服务必须正在运行',
    'Host service does not match deployment user': '宿主服务与部署用户不一致',
    'Cannot verify the host process owner': '无法确认宿主进程的所有者',
    'Could not identify the live persistent data mount': '无法确定正在使用的持久数据挂载',
    'Container settings directory and owner must match host deployment user': '容器的设置目录及其所有者必须与宿主部署用户一致',
    'Unsupported deployment account name': '不支持的部署账户名',
    'Unsupported authorization target': '不支持的授权目标',
    'Unsupported systemctl path': '不支持的 systemctl 路径',
    'CAPTCHA_SETTINGS_DIR must be absolute': 'CAPTCHA_SETTINGS_DIR 必须是绝对路径',
    'Private settings directory must be accessible to the deployment user': '部署用户必须能访问私有设置目录',
    'Private security database and key required': '需要私有的安全数据库及其密钥（权限 0600）',
    'Automatic authorization requires a standard systemd unit without custom drop-ins': '自动授权只支持没有自定义附加配置的标准 systemd 服务',
    'Custom service hooks require manual authorization': '服务使用了自定义启停命令，需要手动授权',
    'Custom service lifecycle actions require manual authorization': '服务使用了自定义生命周期动作，需要手动授权',
    'Privileged service directives require manual authorization': '服务使用了特权指令，需要手动授权',
    'Service unit and its parent directories must be root-owned and not writable by other users': '服务文件及其上级目录必须归 root 所有，且他人不可写',
    'Existing authorization file must be reviewed manually': '已有的授权文件需要人工检查',
    'Existing authorization file differs; preserve it': '已有的授权文件内容不同，已保留',
    'Host update authorization was not granted': '没有授予宿主服务启停权限',
    'Existing custom updater unit preserved': '已保留现有的自定义更新服务',
    'Existing updater configuration differs; review it manually': '现有宿主任务服务的配置不同，请人工检查',
    'Updater started but did not produce a fresh heartbeat': '宿主任务服务已启动，但没有产生新的心跳',
    'A console update or repair is running; try again when it has finished': '网页发起的更新或修复正在执行，请等它完成后重试',
    'The host task service needs a capability': '宿主任务服务至少需要一项授权',
    'The installed release cannot offer the repair without online update': '当前安装的版本不支持只授权 Nginx 修复而不授权在线更新',
    'Online update: authorized and verified only stop/start of': '宿主任务服务：已授权并验证，仅限启停',
    'Online update: reused and verified existing service authorization': '宿主任务服务：沿用已有的启停授权，已验证',
    "Online update: service authorization verified by this run's restart": '宿主任务服务：启停授权已由本次重启验证',
    'Online update: existing job is active; worker refresh deferred.': '宿主任务服务：有任务正在执行，稍后再载入新版本。',
    # Nginx repair
    'Web proxy repair needs the systemd service of the host': 'Nginx 修复需要宿主的 systemd 服务',
    'Upgrade the installed extension to v0.6.6 or later first': '请先升级已安装的扩展',
    'Private extension settings directory required': '需要扩展的私有设置目录',
    'Private extension settings directory required; start the service once after installing': '需要扩展的私有设置目录；安装后请先启动一次服务',
    'Run as the existing deployment user, not root': '请以现有部署用户运行，不要使用 root',
    'Not approved': '未获确认',
    'Repair not approved': '修复未获确认',
    'Repair not configured': '修复没有配置完成',
    'Repair authorization declined': '已拒绝修复授权',
    '--grant-hours must be 1-168': '--grant-hours 必须在 1 到 168 之间',
    'Grant lifetime must be 1-168 hours': '授权有效期必须在 1 到 168 小时之间',
    'The repair grant could not be verified': '无法确认修复授权已生效',
    'The grant is still present': '授权仍然存在',
    'The online update permission could not be verified': '无法确认在线更新授权已生效',
    'Existing trust differs from authorized plan': '现有的代理信任与授权计划不一致',
    'Existing authorization is bound to another listener port': '现有授权绑定的是另一个监听端口',
    'This deployment is already authorized for another port; revoke it first': '此部署已为另一个端口授权，请先恢复原始代理配置',
    'Published port or container network changed since authorization': '授权之后发布端口或容器网络发生了变化',
    'Listener changed since authorization': '授权之后监听端口发生了变化',
    'Installed repair helper matches no release; administrator review required': '已安装的修复器与任何发布版本都不一致，请人工检查',
    'Installed repair helper matches no release; it was left for administrator review': '已安装的修复器与任何发布版本都不一致，已保留，请人工检查',
    'Repair sudo rule without its helper requires administrator review': '存在没有对应修复器的 sudo 规则，请人工检查',
    'An earlier web repair helper exists without its plan; remove it with "install.sh source revoke-repair" first': '存在没有对应计划的旧修复器，请先执行“恢复原始代理配置”',
    'Existing repair sudoers rule requires review': '已有的修复 sudo 规则需要人工检查',
    'Existing custom repair policy preserved': '已保留现有的自定义修复规则',
    'Repair authorization incomplete; retry from the host terminal.': '修复授权没有完成，已撤回，可在宿主终端重试。',
    'Helper upgrade did not complete': '修复器没有更新完成',
    'Invalid helper directory': '修复器目录无效',
    'Invalid private repair plan': '私有修复计划无效',
    'Invalid repair plan': '修复计划无效',
    'Private plan required': '需要私有的修复计划',
    'Private user-owned .env required': '需要归部署用户所有、他人不可写的 .env',
    'Electerm must be running': 'Electerm Web 必须正在运行',
    'Service-level IP overrides require manual review': '服务级环境变量中设置了代理信任，需要人工检查',
    'Loopback root-path source deployment required': '自动修复要求 HOST=127.0.0.1 且未设置 BASE_PATH',
    'Specify the public HTTPS hostname': '请指定公开的 HTTPS 域名',
    'Specify an exact public hostname (without scheme or port)': '请指定准确的域名（不含协议和端口）',
    'Hostname differs from PUBLIC_ORIGIN': '域名与 PUBLIC_ORIGIN 不一致',
    'Complex .env syntax: refusing to change unrelated values': '.env 语法较复杂，为避免影响其他设置，拒绝修改',
    'Repair backup changed': '修复前的备份已被改动',
    '.env changed outside the repair': '.env 在修复之外被修改',
    'Proxy repair rollback incomplete; inspect host logs and backups': '代理修复没有完全撤销，请检查宿主日志与备份',
    'First failure:': '最初的失败：',
    'Not undone or not confirmed:': '未撤销或无法确认：',
    'Undoing the interrupted repair failed:': '补做上次修复的撤销时失败：',
    'no HTTPS Nginx site proxies location / to 127.0.0.1:{}': '没有找到把 location / 转发到 127.0.0.1:{} 的 HTTPS Nginx 站点',
    'More than {} HTTPS sites proxy to this service': '转发到此服务的 HTTPS 站点超过 {} 个',
    'nginx.service is not running': 'nginx.service 没有运行',
    'nginx.service reports no main process ID': 'nginx.service 没有报告主进程',
    '{}, and no other Nginx is running on this host': '{}，且本机没有其他正在运行的 Nginx',
    'Nginx runs in a container or another mount namespace, which this repair cannot manage; add the proxy proof to its configuration by hand (docs/install.md, Limits and manual setup)': 'Nginx 运行在容器或其他挂载命名空间中，此修复功能无法管理；请按 docs/install.zh-CN.md 手动加入代理证明',
    'more than one Nginx is running on this host outside nginx.service': '本机在 nginx.service 之外运行着多个 Nginx',
    'nginx.service runs more than one Nginx master': 'nginx.service 运行着多个 Nginx 主进程',
    'nginx.service main process is not a root Nginx master': 'nginx.service 的主进程不是以 root 运行的 Nginx 主进程',
    'nginx.service reports no main process and its control group holds no Nginx master; Nginx appears to have been started outside systemd (restart it once with: sudo systemctl restart nginx)': 'nginx.service 没有主进程；Nginx 似乎是在 systemd 之外启动的（可执行一次 sudo systemctl restart nginx）',
    'cannot identify the running Nginx binary': '无法确认正在运行的 Nginx 程序',
    'cannot identify the running Nginx binary; reload Nginx after a package upgrade': '无法确认正在运行的 Nginx 程序；升级软件包后请重新加载 Nginx',
    'nginx -T failed; correct the Nginx configuration first\n{}': 'nginx -T 执行失败，请先修正 Nginx 配置\n{}',
    'No HTTPS location / proxies this domain to the loopback port': '没有找到该域名转发到本服务的 HTTPS location /',
    'This site is served over IPv6 only, which the end-to-end check cannot reach': '该站点只监听 IPv6，无法完成端到端检查',
    'This server block proxies to the service in more than one location /': '该 server 块中有多个 location / 转发到本服务',
    'Nginx ignores this server block: an earlier one has the same server_name on the same address and port': 'Nginx 忽略了这个 server 块：同一地址和端口上，前面已有相同的 server_name',
    'Only a regular expression server_name could match this domain': '只有正则表达式 server_name 可能匹配该域名',
    'Nginx configuration must be root-owned and not writable by other users': 'Nginx 配置必须归 root 所有，且他人不可写',
    'Untrusted configuration link': 'Nginx 配置中有不受信任的符号链接',
    'Unexpected answer about the Nginx files': '无法核对 Nginx 配置文件的归属与权限',
    'An Nginx configuration file changed while it was looked at; run this again': '检查过程中 Nginx 配置文件发生了变化，请重新执行',
    'Unsupported Nginx syntax': 'Nginx 配置包含不支持的语法',
    'Embedded Perl requires manual review': 'Nginx 使用了嵌入式 Perl，需要人工检查',
    'Web proxy repair: the running Nginx master could not be verified as the authorized one (its binary, configuration or namespace differ); nothing was changed. If you installed another Nginx on purpose, run revoke-repair and then authorize-repair': '正在运行的 Nginx 与授权时的不一致（程序、配置或命名空间不同），未做任何更改。若是有意更换 Nginx，请先恢复原始代理配置，再重新授权',
    'Web proxy repair: Nginx is not running as the repair was authorized: {}': 'Nginx 没有按授权时的方式运行：{}',
    'Web proxy repair: existing proxy trust not recognized ({}).': '无法识别现有的代理信任（{}）。',
    'This host already trusts a proxy that the installer did not configure; it is kept unchanged.': '此宿主已信任一个不是由安装器配置的代理，保持不变。',
    'Web proxy repair: not offered on this host ({}).': '此宿主不提供 Nginx 修复（{}）。',
    'Web proxy repair: not authorized; authorize later with the authorize-repair command.': '没有授权 Nginx 修复；以后可在“组件管理”中授权。',
    'Terminal repair is not in the site that serves this domain': '旧版终端修复不在此域名所用的站点中',
    'Terminal repair proof differs from .env': '旧版终端修复的凭证与 .env 不一致',
    'Nginx site changed during migration; retry': '迁移过程中 Nginx 站点发生了变化，请重试',
    'Migration failed; the terminal repair was restored.': '迁移失败，已还原旧版终端修复。',
    'Web proxy repair: passwordless helper rule removed': '已移除修复器的免密规则',
    'Web proxy repair: Nginx site restored; helper, plan and backups removed': 'Nginx 站点已恢复，修复器、计划与备份已删除',
    'Web proxy repair: proxy trust removed from .env': '已从 .env 移除代理信任',
    'Repair check failed:': '修复验证失败：',
    '{}: the first visitor of the check got no usable answer (HTTP {})': '{}：验证的第一个来源没有得到可用的应答（HTTP {}）',
    '{}: the second visitor of the check got no usable answer (HTTP {})': '{}：验证的第二个来源没有得到可用的应答（HTTP {}）',
    '{}: the HTTPS route carries no valid proxy proof (HTTP {})': '{}：HTTPS 路由没有带来有效的代理凭证（HTTP {}）',
    '{}: the real client address check did not pass; it could not be confirmed that two sources are told apart (HTTP 204 for both)': '{}：真实访客 IP 验证未通过，未能确认两个来源可以被正确区分（两者均得到 HTTP 204）',
    '{}: the site answers differently since the change ({} before, {} after)': '{}：修改后站点的应答与之前不同（之前 {}，之后 {}）',
    'The Nginx change is still there after the rollback': '回滚后 Nginx 的修改仍然存在',
    'The root helper did not name every site again after the rollback': '回滚后修复器没有再次报告每个站点',
    'The proxy trust was changed since the repair': '代理信任在修复之后被修改',
    'The private proof is not where it was before the repair': '回滚后私有证明的位置与修复前不同',
    'The proxy trust differs from that of before the repair': '回滚后代理信任与修复前不同',
    'Web repair helper: {}': '修复器：{}',
    # Tianai
    'The Tianai runtime is not installed in this deployment': '此部署没有安装天爱运行时',
    'The security settings could not be read, so it is not certain that sign-in works without Tianai; start the service (and upgrade CAPTCHA Plus if it is older than v0.14.2), then try again': '无法读取安全设置，不能确认去掉天爱后仍可登录；请启动服务（若 CAPTCHA Plus 早于 v0.14.2 请先升级）后重试',
    'Tianai is a required sign-in CAPTCHA of this deployment. Choose and test another CAPTCHA in the web security console first, then uninstall the runtime': '天爱是此部署必需的登录验证码。请先在网页安全控制台中改选并测试其他验证码，再卸载运行时',
    'The container of this deployment is not there': '找不到此部署的容器',
    'Run this as the user who owns the deployment': '请以部署的所属用户运行',
    'The Java runtime could not be installed or did not pass its self-test; the previous files are unchanged': 'Java 运行时未能安装或没有通过自检；原有文件未改动',
    'The new Java runtime is not complete; the previous files are unchanged': '新的 Java 运行时不完整；原有文件未改动',
    'The new Java runtime is not complete': '新的 Java 运行时不完整',
    'Tianai became a required sign-in CAPTCHA meanwhile; nothing was removed': '天爱在此期间被设为必需的登录验证码，未移除任何内容',
    'Invalid runtime directory': '运行时目录无效',
    # Backups
    'Private backup directory required: {}': '备份目录必须是私有的：{}',
    'Not enough free space for the backup: {} needed, {} free': '磁盘空间不足，无法备份：需要 {}，剩余 {}',
    'The security settings directory of this deployment was not found': '找不到此部署的安全设置目录',
    'The security settings directory was not found': '找不到安全设置目录',
    'Invalid security settings directory': '安全设置目录无效',
    'The security settings of this deployment are readable only by root; run this as root': '此部署的安全设置只有 root 可以读取，请以 root 运行',
    'The security database cannot be decrypted with its key; nothing was backed up': '安全数据库无法用其密钥解密，未创建备份',
    'The security database copy could not be checked: {}': '无法检查安全数据库的副本：{}',
    'No container image to check the security database with': '没有可用于检查安全数据库的容器镜像',
    'The extension files changed while they were copied; try again': '复制期间扩展文件发生了变化，请重试',
    'Unsupported file in the extension directory: {}': '扩展目录中有不支持的文件：{}',
    'No such backup of this deployment: {}': '此部署没有这个备份：{}',
    'Unreadable backup manifest': '备份清单无法读取',
    'Refusing to delete a directory that is not a backup of this deployment: {}': '拒绝删除不属于此部署备份的目录：{}',
    'Backup not removed:': '没有删除备份：',
    'The security database and the key of this backup do not belong together': '此备份中的安全数据库与密钥不匹配',
    'The copied extension does not match the backup': '复制出的扩展与备份不一致',
    'Restoring needs the systemd service of the host': '恢复需要宿主的 systemd 服务',
    'Rollback: the service could not be stopped first.': '回滚：未能先停止服务。',
    'Verification record not written:': '未能写入验证记录：',
    # Removal
    'The confirmation word was not entered': '没有输入确认词',
    'Refusing to delete an unexpected path: {}': '拒绝删除意外的路径：{}',
    # Menu
    'Installer menu needs a terminal ({}). For unattended use run install.sh with explicit arguments, e.g. install.sh docker upgrade --compose-file FILE --yes': '安装菜单需要终端（{}）。无人值守时请用明确的参数运行 install.sh，例如 install.sh docker upgrade --compose-file FILE --yes',
}
_patterns = None


def _compiled():
    global _patterns
    if _patterns is None:
        _patterns = [
            (re.compile('(.+?)'.join(re.escape(p) for p in key.split('{}')), re.S), zh)
            for key, zh in ZH.items()
            if '{}' in key
        ]
        # The most specific wording first.
        _patterns.sort(key=lambda item: -len(item[0].pattern))
    return _patterns


def text(message, language=None):
    """A fixed message in the chosen language; anything else is returned as it is."""
    message = str(message)
    language = language or lang.current()
    if language != 'zh':
        return lang.pick(message, language) if language else message
    if message in ZH:
        return ZH[message]
    picked = lang.pick(message, language)
    if picked != message:
        return picked
    for pattern, zh in _compiled():
        match = pattern.fullmatch(message)
        if match:
            return zh.format(*(text(part, language) for part in match.groups()))
    return message


_codes = {}


def code(name, language=None):
    """The console's own explanation of a fixed job error code (settings/job-errors.js)."""
    if not _codes:
        source = (ROOT / 'settings' / 'job-errors.js').read_text(encoding='utf8')
        for key, en, zh in re.findall(
            r"^  '([a-z-]+)': \['((?:[^'\\]|\\.)*)', '((?:[^'\\]|\\.)*)'\]", source, re.M
        ):
            _codes[key] = [v.replace("\\'", "'") for v in (en, zh)]
    if name not in _codes:
        return str(name)
    en, zh = _codes[name]
    return zh if (language or lang.current()) == 'zh' else en


def failed_program(exc, language=None):
    """Which program failed; its whole command line, with paths and possibly
    values, is in the operation log only."""
    words = [str(a) for a in (exc.cmd if isinstance(exc.cmd, (list, tuple)) else [exc.cmd])]
    if words[1:2] == ['-c']:
        words = words[2].split()
    while len(words) > 1 and (words[0].endswith('sudo') or words[0].startswith('-')):
        words = words[1:]
    name = ' '.join([words[0].rsplit('/', 1)[-1], *(w for w in words[1:3] if w.isalpha())])
    return lang.t(
        f'程序 {name} 执行失败（退出码 {exc.returncode}）',
        f'{name} failed (exit status {exc.returncode})',
        language,
    )


def explain(exc, language=None):
    """What to tell the administrator about an exception."""
    if isinstance(exc, KeyboardInterrupt):
        return text('Interrupted with Ctrl+C', language)
    if isinstance(exc, subprocess.CalledProcessError):
        return failed_program(exc, language)
    own = getattr(exc, 'code', None)
    if own and str(exc) == own:
        return code(own, language)
    if exc.__class__.__name__ == 'HelperFailed':
        return code(own, language)
    return text(exc, language)


def say(message, *values, **options):
    print(text(message), *values, **options)
