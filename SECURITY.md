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
- 密钥字段使用 AES-256-GCM 加密存储在私有目录（0700）；常规接口不返回原值，查看单个隐藏字段需要重新验证管理员密码并留下审计记录。
- 每个版本在发布前须通过本地与 GitHub Actions 的全部必需检查，包括 CodeQL、依赖审计与一次性容器中真实的 systemd、sudo、Nginx 与 Docker 集成测试。
- 隐私与密钥扫描：文件、全部可达历史、提交与标签说明和发布说明在发布前都要通过 `tools/check-privacy.py`。已知的私有标识只以带密钥的 HMAC 摘要保存，扫描结果只给出位置与规则，不回显匹配内容。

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

- The web process never gains general sudo. The host update service and the root helper perform fixed operations only; sudoers grants list fixed commands and require explicit administrator consent in a terminal; uninstall revokes what install granted.
- Before Nginx parses any configuration as root, the helper verifies ownership, symlinks and paths across the whole include tree. Every change has a transaction journal, backups and rollback.
- On Docker hosts the root host agent performs fixed operations on the one registered Compose service only. Online update and proxy repair are granted separately and neither includes the other; a repair grant expires and is single use. The container gets only its private request folder, never the Docker socket, privileged mode or host paths; the agent reads that folder through descriptors that follow no links.
- Persistence fails closed: CAPTCHA Plus stays registered by default (a systemd start check for source hosts, the deployment's own Compose file for Docker). The generated `config.js` checks the host before loading, so a host whose sign-in would not call the extension does not start; a source service in which CAPTCHA Plus does not answer after starting fails that start; on Docker hosts administered as root the host agent stops a container in which CAPTCHA Plus does not answer.
- Trusted client IP: loopback and container-gateway peers are never taken for visitors; a container gateway is trusted only together with the private token; never a subnet or forwarding headers alone.
- Secret fields are stored with AES-256-GCM in a private (0700) directory. Ordinary API responses never return them; revealing one field requires the administrator password again and is audited.
- Every release must pass all required checks locally and in GitHub Actions, including CodeQL, dependency audit and real systemd, sudo, Nginx and Docker integration tests in disposable containers.
- Privacy and secret scan: files, all reachable history, commit and tag messages and the release notes must pass `tools/check-privacy.py` before publication. Known private identifiers are stored only as keyed HMAC digests, and findings give the location and rule, never the matched text.
- Release integrity: installs and updates fetch this repository's stable tags over HTTPS. Tags are annotated but not signed, and the update service verifies no signature, so trust rests on the GitHub account and the repository rulesets that require every check. The bundled Tianai JAR is rebuilt byte for byte in CI and its checksum is committed.
- Known limitation: behind a reverse proxy, the official host's own login backoff is shared by all visitors (see [the installation guide](docs/install.md#known-limitation-the-hosts-login-backoff-behind-a-proxy)).
