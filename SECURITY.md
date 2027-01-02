# 安全策略 · Security Policy

**简体中文** · [English](#english)

## 支持的版本

只有最新的正式版本（[GitHub Releases](https://github.com/nljie1103/electerm-web-captcha-plus/releases/latest)）接收安全修复。修复以新的补丁版本发布，不改写已发布的版本或标签；请通过后台在线更新或安装器升级。唯一的例外是 v0.9.1 的隐私修复：为移除误入仓库的部署信息，历史提交与标签经维护者批准重写过一次，版本号、发布日期与功能不变（影响见 v0.9.1 发布说明）。

## 报告漏洞

请勿在公开渠道披露未修复的漏洞。通过 GitHub 的
[私密漏洞报告](https://github.com/nljie1103/electerm-web-captcha-plus/security/advisories/new)
提交，并尽量包含：

- 受影响的版本、部署方式（源码或 Docker Compose）与宿主版本；
- 复现步骤、请求或配置片段（请删除真实密钥、密码、域名与 IP）；
- 实际影响，以及是否需要已登录的管理员会话或服务器本地账户。

维护者会尽快确认收到并评估。确认的问题在修复版本发布后通过 GitHub 安全公告披露，并在报告者同意时致谢。

## 范围

| 范围内 | 范围外 |
|:---|:---|
| 登录验证码、邮箱 OTP、TOTP 与恢复码流程 | 官方 Electerm Web 宿主本身的问题（请向[上游](https://github.com/electerm/electerm-web)报告） |
| 安全控制台、管理接口与加密配置存储 | 第三方验证码厂商的服务与 SDK |
| 安装器、在线更新服务、sudoers 授权与 root 修复器 | 需要服务器 root 权限或已泄露 `settings.key` 才能利用的问题 |
| 内置天爱服务桥接与运行管理 | 未按文档配置（如公网暴露未认证服务）造成的问题 |

## 安全设计要点

- 网页进程永远不获得通用 sudo 权限。宿主更新服务与 root 修复器只执行固定操作，sudoers 只授权固定命令，授权须管理员在终端明确同意；卸载撤销安装时授予的权限。
- root 修复器在 Nginx 以 root 解析任何配置前校验整个 include 树的所有权、符号链接与路径，所有变更带事务日志、备份与回滚。
- Docker 主机的 root 宿主代理只对已注册的一个 Compose 服务执行固定操作；“在线更新”与“反向代理修复”两种能力分别授权、互不包含，修复授权限时且仅可使用一次。容器只获得私有请求目录，从不获得 Docker Socket、特权模式或宿主路径；宿主代理通过不跟随链接的描述符读取该目录。
- 持久化失败关闭：CAPTCHA Plus 默认保持注册（源码部署的 systemd 启动检查，Docker 部署写入其 Compose 文件）。生成的 `config.js` 在加载前检查宿主，登录不会调用扩展的宿主不会启动；源码服务启动后 CAPTCHA Plus 不响应则本次启动失败；root 管理的 Docker 主机上，宿主代理停止 CAPTCHA Plus 不响应的容器。
- 可信 IP：本机回环与容器网关对端从不被当作访客；容器网关只有同时带有私有令牌才被信任；从不信任网段或单独的转发头。
- 密钥字段使用 AES-256-GCM 加密存储在私有目录（0700）；常规接口不返回原值，查看单个隐藏字段需要在当前会话中验证过一次管理员密码，并留下审计记录。
- 安全控制台：每个页面和请求都要求管理员真实的 Electerm 登录会话，不可关闭；进入时另需验证一次密码（可选，默认开启）。授权只保存在服务端内存中并绑定该会话。商业验证码测试在独立窗口中运行，厂商脚本只能访问测试本身。
- 每个版本在发布前须通过本地与 GitHub Actions 的全部必需检查，包括 CodeQL、依赖审计与一次性容器中真实的 systemd、sudo、Nginx 与 Docker 集成测试。
- 隐私与密钥扫描分两层：公开层（无密钥，也用于外部贡献的 PR）检查通用规则；维护者层使用 Actions 密钥检查已登记的私有标识，只在本仓库自身的推送与 PR 中运行，发布时缺少密钥即失败。工作流不使用会以密钥运行不可信代码的触发方式。已知的私有标识只以带密钥的 HMAC 摘要保存，扫描结果只给出位置与规则，不回显匹配内容。
- 发布真实性：自 v0.10.0 起，每个发布标签都由所有者的 Ed25519 发布密钥（`SHA256:6jRcxpZygFvxY/Raeorho+A5wPsfxfF27AIWMqtmJ0o`）签名。自 v0.14.0 起，`bootstrap.sh`、在线更新与 `electerm-captcha` 命令在执行下载内容之前校验该签名，所用密钥绝不来自下载内容；签名缺失、来自其他密钥或不匹配时一律拒绝。更新服务还会拒绝之后指向其他提交的标签。首次安装仍信任 GitHub 提供的 `bootstrap.sh`；由 v0.13.0 及更早版本发起的更新不会校验签名（[详细说明](docs/install.zh-CN.md#发布签名)）。内置天爱 JAR 在 CI 中逐字节重建，摘要已提交到仓库。
- 商业验证码：访客浏览器直接与厂商通信，并只为已启用的供应商加载厂商原版 SDK。服务器从不代理、镜像或模拟这些交互。服务器自身的校验请求只共享连接，不共享令牌或结果：每个令牌只提交一次，结果只使用一次。
- 验证在服务端强制执行：登录在宿主密码之前核验回执；供应商的主机名与动作来自可信配置；无法核验时拒绝。备用验证码默认关闭；开启后也只替换由服务端健康监测确认不可用的那一项，其他验证项仍须全部通过，请求中的任何内容都无法触发或选择替换方式；过载时的失败不计入。腾讯云与极验需要单独开启，且只在服务器持续得不到其响应时替换。厂商在自身故障期间放行的结果（极验 “bypass status”）不算通过。
- 直连源站：能绕过反向代理直接访问源站端口的攻击者可以绕过只由代理提供的属性。请让 Electerm 只监听回环地址、限制源站只接受 CDN 回源或使用隧道，并为未知主机名设置默认拒绝（见[安装指南](docs/install.zh-CN.md#源站加固)）。安装器从不修改防火墙或 CDN。
- 登录等待：官方宿主按连接地址统计登录失败。代理能证明访问者地址时，由 CAPTCHA Plus 改为按访问者计数；否则仍由代理后的所有访问者共用（见[安装指南](docs/install.zh-CN.md#代理之后的宿主登录退避)）。
- 登录会话：已保存且要求更高的修改，会通过宿主自己的退出流程结束从未满足新要求的会话，包括其 WebSocket 连接；被拒绝或放宽的修改不结束任何会话（[说明](docs/install.zh-CN.md#修改设置后的登录会话)）。
- 已知限制：hCaptcha 的校验结果不在扩展中核对主机名，依赖 hCaptcha 后台为站点密钥限定的域名；请在 hCaptcha 后台只登记真实域名。外部从不含 CAPTCHA Plus 挂载的 Compose 文件重建容器时，在宿主代理恢复之前存在短暂的仅密码登录窗口（见[安装指南](docs/install.zh-CN.md#持久化的剩余窗口docker)）。

<a id="english"></a>

## Supported versions

Only the latest stable release receives security fixes. Fixes ship as a new patch release; published releases and tags are never rewritten. Upgrade through the console's online update or the installer. The single exception is the v0.9.1 privacy remediation: to remove deployment details committed by mistake, the history and tags were rewritten once with the maintainer's approval; version numbers, release dates and functionality are unchanged (see the v0.9.1 release notes for the consequences).

## Reporting a vulnerability

Do not disclose an unfixed vulnerability publicly. Use GitHub
[private vulnerability reporting](https://github.com/nljie1103/electerm-web-captcha-plus/security/advisories/new)
and include, where possible:

- the affected version, deployment type (source or Docker Compose) and host version;
- reproduction steps, requests or configuration excerpts, with real keys, passwords, domains and IP addresses removed;
- the impact, and whether exploitation needs an authenticated administrator session or a local server account.

The maintainer acknowledges and triages reports as soon as possible. Confirmed issues are disclosed in a GitHub security advisory after the fixed release is published, crediting the reporter if they agree.

## Scope

In scope: the CAPTCHA, email OTP, TOTP and recovery-code login flows; the security console, management API and encrypted settings store; the installer, host update service, sudoers grants and root repair helper; the embedded Tianai bridge and process manager.

Out of scope: issues in the official Electerm Web host (report them [upstream](https://github.com/electerm/electerm-web)); third-party CAPTCHA vendor services and SDKs; attacks that already require root on the server or a leaked `settings.key`; deployments that ignore the documentation, such as exposing unauthenticated services to the internet.

## Security design

- The web process never gains general sudo. The host update service and the root helper perform fixed operations only; sudoers grants list fixed commands and require explicit administrator consent in a terminal; online update and console proxy repair are authorized and withdrawn separately, and neither includes the other; uninstall revokes what install granted.
- Before Nginx parses any configuration as root, the helper verifies ownership, symlinks and paths across the whole include tree. Every change has a transaction journal, backups and rollback.
- On Docker hosts the root host agent performs fixed operations on the one registered Compose service only. Online update and proxy repair are granted separately and neither includes the other; a repair grant expires and is single use. The container gets only its private request folder, never the Docker socket, privileged mode or host paths; the agent reads that folder through descriptors that follow no links.
- Persistence fails closed: CAPTCHA Plus stays registered by default (a systemd start check for source hosts, the deployment's own Compose file for Docker). The generated `config.js` checks the host before loading, so a host whose sign-in would not call the extension does not start; a source service in which CAPTCHA Plus does not answer after starting fails that start; on Docker hosts administered as root the host agent stops a container in which CAPTCHA Plus does not answer.
- Trusted client IP: loopback and container-gateway peers are never taken for visitors; a container gateway is trusted only together with the private token; never a subnet or forwarding headers alone.
- Secret fields are stored with AES-256-GCM in a private (0700) directory. Ordinary API responses never return them; revealing one field requires the administrator password once in the session and is audited.
- Security console: every page and request needs the administrator's genuine Electerm session, which cannot be switched off; entering it also takes the password once (optional, on by default). The authorization is kept in the server's memory only and bound to that session. Commercial CAPTCHA tests run in a window of their own, where a vendor's script reaches the test and nothing else.
- Every release must pass all required checks locally and in GitHub Actions, including CodeQL, dependency audit and real systemd, sudo, Nginx and Docker integration tests in disposable containers.
- Privacy and secret scan, in two layers: the public layer (no key; also for pull requests from forks) applies the generic rules; the maintainer layer checks registered private identifiers with an Actions secret, runs only for this repository's own pushes and pull requests, and fails a release when the key is missing. No workflow uses a trigger that runs untrusted code with secrets. Known private identifiers are stored only as keyed HMAC digests, and findings give the location and rule, never the matched text.
- Verification is enforced on the server: sign-in checks the receipt before the host password, providers bind hostname and action from trusted configuration, and anything that cannot be verified is refused. Fallback CAPTCHAs are off by default; when enabled, only a slot the server's health monitor confirmed unavailable is replaced, every other slot is still required, nothing in a request can trigger or choose a replacement, and failures under overload do not count. Tencent and GeeTest need a switch of their own and are replaced only while this server keeps getting no answer from them. An answer a vendor lets through during an incident of its own (GeeTest's "bypass status") is not a pass.
- Direct origin access: an attacker who reaches the origin port directly bypasses whatever only the proxy provides. Keep Electerm on loopback, restrict the origin to CDN pulls or a tunnel, and give Nginx a default deny for unknown host names (see [the installation guide](docs/install.md#origin-hardening)). The installer never changes firewalls or CDNs.
- Known limitations: hCaptcha results are not checked for the hostname by the extension; it relies on the domains hCaptcha's dashboard allows for the site key, so register only your real domains there. When the container is recreated externally from a Compose file without the CAPTCHA Plus mounts, sign-in is password-only for a short time until the host agent restores it (see [the installation guide](docs/install.md#the-remaining-persistence-window-docker)).
- Release authenticity: every release tag since v0.10.0 is signed with the owner's Ed25519 release key (`SHA256:6jRcxpZygFvxY/Raeorho+A5wPsfxfF27AIWMqtmJ0o`). Since v0.14.0 `bootstrap.sh`, the online update and the `electerm-captcha` command verify that signature before anything from the download runs, with a key that never comes from the download, and refuse a missing, foreign or non-matching signature. The update service also refuses a tag that later points to another commit. The first installation still trusts `bootstrap.sh` as served by GitHub, and the update from v0.13.0 or earlier is made by a version that verifies nothing ([details](docs/install.md#release-signatures)). The bundled Tianai JAR is rebuilt byte for byte in CI and its checksum is committed.
- Commercial CAPTCHAs: the visitor's browser talks to the vendor directly and loads the vendor's unmodified SDK, only for enabled providers. This server never proxies, mirrors or simulates those interactions. Its own verification requests share connections, never tokens or results: every token is sent once and its answer is used once.
- Sign-in delays: the official host counts failed sign-ins per connection address. Where the proxy proves the visitor's address, CAPTCHA Plus keeps that count per visitor instead; elsewhere it stays shared by all visitors of the proxy (see [the installation guide](docs/install.md#the-hosts-login-backoff-behind-a-proxy)).
- Sessions: a committed change that asks for more ends the sessions that never showed it, through the host's own sign-out, WebSockets included; refused and loosening changes end none ([details](docs/install.md#sessions-after-a-change)).
