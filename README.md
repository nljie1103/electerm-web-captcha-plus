<div align="center">

# 🛡️ Electerm Web CAPTCHA Plus

**为原版 Electerm Web 提供独立的登录安全扩展。**

面向自托管 Electerm Web 的部署管理员，
在保留官方终端与登录界面的同时，按需增加验证码、二次验证和访问防护。

[![Version](https://img.shields.io/badge/version-v0.16.3-7356d8?style=for-the-badge)](https://github.com/nljie1103/electerm-web-captcha-plus/releases/tag/v0.16.3)
[![License](https://img.shields.io/badge/license-MIT-2da44e?style=for-the-badge)](LICENSE)
[![Node.js](https://img.shields.io/badge/Node.js-24%2B-339933?style=for-the-badge&logo=nodedotjs&logoColor=white)](https://nodejs.org/)

**简体中文** · [English](README_en.md)

[安装指南](docs/install.zh-CN.md) · [验证码申请](docs/providers.zh-CN.md) · [版本发布](https://github.com/nljie1103/electerm-web-captcha-plus/releases)

</div>

---

## ✨ 功能特性

| 功能 | 说明 |
|:---|:---|
| 🧩 **多种验证码** | 支持本地字符、ALTCHA、内置天爱（宝塔管理目录之外）及商业验证码，多选时全部通过；每项有独立状态与重试，统一且可配置的验证有效期（默认 120 秒） |
| 🩺 **可用性** | 后台健康监测、天爱自动恢复与空闲休眠；可选的按验证项备用字符验证码（默认关闭，其他验证项仍须全部通过） |
| 🔐 **二次验证** | 邮箱 OTP、TOTP 身份验证器，可选择全部通过或二选一，支持一次性恢复码 |
| 🌐 **访问防护** | 可信 IP 来源、Nginx 后台一键修复（源码与 Docker）、白名单、单 IP 临时封禁与全局暂停登录 |
| 🚦 **限流与资源保护** | 按 IP、IPv6 前缀、会话、账号与全局的每秒/每分钟限制，并发与有界队列，按验证码服务商的资源预算，强制上限不可关闭，控制台实时状态（[说明](docs/rate-limiting.zh-CN.md)） |
| ⚙️ **可视化管理** | 只能在真实的 Electerm 登录会话中使用，每个会话验证一次密码（可选，默认开启），修改配置不再反复输入；中英文界面、分阶段验证码测试，邮件服务器、测试邮件与邮箱二次验证相互独立 |
| 💾 **持久化配置** | 加密保存密钥、安全审计、配置恢复及 TOTP 防重放 |
| 🔄 **在线更新** | 正式版检查、独立宿主更新服务（Docker 主机为权限受限的 root 宿主代理）及手动安装回退 |
| 🛡️ **持久保护** | 默认保持注册：Docker 写入部署自己的 Compose 文件（面板重建、更新镜像后仍在），源码部署每次启动前检查；宿主不再执行验证时拒绝启动，绝不只凭密码登录 |
| 📦 **安装管理** | 交互菜单：源码、官方 Docker Compose 与 `docker run` 容器的安装、升级、组件管理、反向代理修复、维护诊断与卸载；安装后可随时运行管理命令 `electerm-captcha` |

扩展基于官方登录扩展接口，不修改宿主认证源码，不替换终端，不包含多用户管理功能。

### 验证码支持

| 类型 | 实现 |
|:---|:---|
| `image` | 本地字符验证码 |
| `altcha` | 本地工作量证明 |
| `tianai` | 内置天爱：拼图、旋转、还原、文字点选及工作量证明 |
| `tencent` / `geetest` | 腾讯云验证码 / 极验 GT4 |
| `turnstile` / `hcaptcha` / `recaptcha` | Cloudflare Turnstile / hCaptcha / Google reCAPTCHA Enterprise |
| `slider` | 旧版滑块，仅为兼容保留，不建议单独用于公网防护 |

商业验证码需要自行申请密钥并验证真实域名，详见 [商业验证码申请教程](docs/providers.zh-CN.md)。

> **可安装不等于支持天爱。** CAPTCHA Plus 可安装并运行在任意目录，包括宝塔面板管理的目录。但在宝塔会重置权限的目录树内（例如 `/www/server/panel/data/compose/<项目>`），内置天爱**不受支持**并保持禁用，其他验证码照常工作。**推荐**将 Electerm Web 部署在这些目录之外，例如 `/www/docker/<项目>`。详见 [CAPTCHA Plus 与天爱的支持范围](docs/compatibility.zh-CN.md)。

---

## 💻 系统要求

| 部署方式 | 前置条件 |
|:---|:---|
| 源码部署 | 已构建、支持登录扩展接口的 Electerm Web，Node.js 24+、npm |
| Docker Compose 或 `docker run` | 官方 `zxdong262/electerm-web` 镜像、Docker Engine；Compose 部署还需兼容的 Compose |
| 安装管理器 | Linux/macOS、Bash、Python 3、Git、tar |
| 内置天爱（可选） | 通过安装器的 `--tianai` 安装的内置 Java 21 运行时；仅支持宝塔管理目录之外的位置（见下文） |

已测试的 Electerm Web 版本为 6.3.6 至 6.8.9（官方镜像最新测试到 6.8.6），版本、摘要与部署组合见[支持范围](docs/compatibility.zh-CN.md#已测试的-electerm-web-版本)。原生设置菜单要求包含 [官方 PR #43](https://github.com/electerm/electerm-web/pull/43)（`f9bca38` 或兼容后续版本）；旧版兼容宿主可直接访问安全控制台。本地字符与旧版滑块需要可用的 canvas 二进制及字体。

正式发布版本以 GitHub Release 为准。每个版本发布前均在 GitHub Actions 的 AMD64 与 ARM64 上实际执行：源码安装、升级、回滚与卸载，官方 Docker 镜像的 Compose 安装与升级（6.3.6）、root 宿主代理与 `docker run` 容器（6.8.6），以及在 Debian 12（sudo）、Ubuntu 26.04（sudo-rs）、宝塔/aaPanel 目录布局的 Nginx 及其在 Ubuntu 26.04（sudo-rs）上的组合中的反向代理 IP 修复（含面板在服务之外重启 Nginx 的情形）。宝塔面板本身与真实商业账号仍需自行验收。

---

## 🚀 快速安装

> **安装前：** 备份宿主持久化数据及扩展配置目录（包含 `settings.sqlite`、`settings.key`），保留主机恢复权限。启用 `ENABLE_AUTH=1`、设置强 `SERVER_PASS`；HTTPS 反向代理时填写准确的 HTTPS `PUBLIC_ORIGIN`（无路径及末尾斜杠），本地 HTTP 时留空。建议每个部署只使用一个 HTTPS 登录域名，启用商业验证码时尤其如此，见[登录域名与多域名](docs/providers.zh-CN.md#登录域名与多域名)。不要直接在公网开放未验证的服务。

### 一键部署

确认信任本项目的 [安装脚本](bootstrap.sh) 后，在服务器终端复制以下一条命令（需要 curl）：

```bash
curl -fsSL https://raw.githubusercontent.com/nljie1103/electerm-web-captcha-plus/v0.16.3/bootstrap.sh | bash
```

自动下载固定版本并进入管理菜单：先只读检测常见宿主路径、官方 Compose 项目与容器（唯一匹配时直接选中），显示部署、版本、服务、组件与授权状态。每次更改都先显示一份完整计划，**只确认一次**；确认前不做任何更改：

| 菜单 | 用途 |
|:---|:---|
| 1 安装 / 升级 | 首次安装时一次输入选定组件（直接回车为全部，`13` 为天爱与 Nginx，`5` 为仅核心扩展）；已安装时直接升级，组件与授权保持现状 |
| 2 组件管理 | 天爱运行时、在线更新、Nginx 反向代理管理（检测与验证、授权在网页中修复、在终端立即修复、撤销授权、恢复原始配置） |
| 3 服务维护与诊断 | 全面健康与安全检查、重启、限流状态、日志 |
| 4 备份与恢复 | 创建与恢复本地备份、回滚到指定正式版本、保留设置、清理 |
| 5 卸载 | 标准卸载（保留扩展数据）或完全卸载 |
| 6 语言设置 | 简体中文、English |

安装完成后，随时运行 `electerm-captcha` 打开同一菜单，`electerm-captcha help` 查看 `status`、`doctor`、`logs`、`update`、`repair` 等命令；只读命令可离线使用，不需要 Electerm Web 正在运行，详见 [管理命令](docs/install.zh-CN.md#管理命令-electerm-captcha)。

宝塔等以 root 管理的 Docker 主机：在线更新与反向代理修复由权限受限的 root 宿主代理执行，容器不获得 Docker Socket，详见 [安装指南](docs/install.zh-CN.md#以-root-管理的-docker-主机宝塔--aapanel)。

新部署默认监听 `127.0.0.1:8082`，密码保存在新部署目录的私有 `.env` 文件中；通过 HTTPS 反向代理远程访问。查询与卸载使用显式命令；不会以 root 运行构建、安装系统依赖或覆盖自定义配置；systemd 停启可能需要 sudo 授权。

已有 Compose 服务须使用持久化 `/home/electerm/data` 和对应的 DB_PATH。CAPTCHA Plus 注册在该 Compose 文件中（标记注释之间），编辑文件时请保留这些行。用 `docker run` 启动的容器以 `--container <容器名>` 代替 Compose 文件；复杂自定义配置需人工适配。无交互终端时可传入明确参数，详见 [安装指南](docs/install.zh-CN.md)。

<details>
<summary>已有手动注册或自定义 config.js 的部署</summary>

停止宿主、备份数据后，在扩展仓库执行：

```bash
npm ci --include=dev
node scripts/manage-host.js install /opt/electerm-web
```

安装脚本不会覆盖自定义 `config.js`。如需手动合并，请将实际扩展入口引入现有 `extensions` 数组，保留其他扩展；官方仅允许一个扩展接管登录流程。详细说明见 [安装指南](docs/install.zh-CN.md)。

</details>

---

## ⚙️ 使用与配置

登录官方 Electerm Web，打开 **设置 → 登录安全**。独立控制台在新标签页中打开，沿用原宿主会话，不需要第二套账号。旧宿主可直接访问 `/captcha-settings/`；如设定了 `BASE_PATH=/terminal`，访问 `/terminal/captcha-settings/`。

在 **在线更新** 栏目可检查正式发布版本；安装时选择该组件后即可直接网页升级，详见 [安装指南](docs/install.zh-CN.md#在线更新)。网页端反向代理 IP 修复是另一项独立授权：安装器推断 HTTPS 域名与站点，可在同一份安装计划中授权，也可以随时单独授予或撤销，见[反向代理 IP 一键修复](docs/install.zh-CN.md#反向代理-ip-一键修复)。

默认无需先启用验证码即可进入后台。保存配置后立即应用到新登录流程，不必重启宿主；已登录会话保持有效，旧挑战、回执及未完成的二次验证失效。

| 环境变量 | 用途 |
|:---|:---|
| `ENABLE_AUTH` / `SERVER_PASS` | 官方宿主认证与管理员密码 |
| `PUBLIC_ORIGIN` | HTTPS 反向代理的真实来源（建议的唯一登录域名） |
| `CAPTCHA_SETTINGS_DIR` | 私有持久化配置目录；默认位于 DB_PATH 下的 captcha-plus |
| `PLUS_LOGIN_IP_SOURCE` / `PLUS_TRUSTED_PROXY_IPS` | 可信 IP 获取方式与代理范围 |
| `CAPTCHA_TYPE` / `MFA_MODE` | 验证码组合及二次验证模式的初始设置 |
| `TIANAI_URL` / `TIANAI_TOKEN` | 可选的外部天爱服务配置 |

完整字段见 [.env.example](.env.example)。网页保存的配置优先于环境默认值。需要内置天爱时，可使用安装器 `--tianai` 或在扩展目录执行 `npm run setup`；无需额外天爱容器，详见 [天爱配置](services/tianai/README.md)。

---

## 💾 数据存储与安全

| 数据 | 存储位置 / 保留方式 |
|:---|:---|
| 安全策略、加密凭据、审计、恢复码摘要及 TOTP 防重放记录 | `settings.sqlite` |
| 配置加密密钥 | `settings.key` |
| 验证码挑战、回执及限流状态 | 单进程内存 |
| SSH 书签与终端数据 | 原宿主数据目录，由官方管理 |
| 备份 | 宿主私有目录；手动备份只由您删除，自动备份在健康检查通过后默认保留最近 2 个（[说明](docs/install.zh-CN.md#备份与恢复)） |

扩展配置目录默认是 `DB_PATH/captcha-plus`，可通过 `CAPTCHA_SETTINGS_DIR` 指定其他绝对私有路径（宿主进程可写、权限 0700，不得位于静态资源目录）。升级前会自动备份其中的设置；另请自行备份宿主数据。标准卸载保留原宿主及扩展数据，但不再提供额外登录保护。配置库与 Plus 独立，不自动迁移。

- 常规配置接口不返回密钥原值；查看单个隐藏字段需在当前会话中验证过一次管理员密码，并记录不含原值的审计。30 秒、切换栏目或窗口失焦时自动隐藏，剪贴板不会自动清空。
- 安全控制台的每个请求都要求管理员的真实登录会话；进入时的密码步骤可以关闭，登录会话要求不能关闭（见[说明](docs/install.zh-CN.md#安全控制台)）。
- 商业验证码测试在独立窗口中加载供应商 SDK，该窗口只能访问测试本身，不能访问控制台的其他内容。验证码由服务端核验，不能用测试密钥保护生产服务。
- 反向代理部署未配置可信 IP 来源时，所有访客共用代理地址的按 IP 限额（例如验证码签发，可在“限流与资源保护”中调整）；完成 IP 修复后按真实访客地址分别计算。
- 官方宿主自带的登录退避按连接地址计数。代理 IP 修复后，每个访问者只为自己的失败等待；未修复时所有访客仍共用（[说明](docs/install.zh-CN.md#代理之后的宿主登录退避)）。
- 保存更严格的安全设置时，不符合新要求的登录会话会结束，包括其终端连接；其他修改不影响已有登录（[哪些结束，哪些保留](docs/install.zh-CN.md#修改设置后的登录会话)）。
- 每个站点请只运行一个进程，备用进程可以等待接管（[说明](docs/install.zh-CN.md#一个站点一个进程)）。白名单会话的持续 IP 校验需要宿主支持，详见 [可能的宿主能力](docs/host-extension-api.md)。
- 不要删除密钥或数据库来恢复登录；应先限制外部访问，从已知良好的完整备份恢复。

---

## 🛠️ 技术栈

| 层级 | 技术 | 用途 |
|:---|:---|:---|
| 扩展服务 | Node.js 24+、ES Modules | 官方扩展接口、认证与管理路由 |
| 前端 | React、Ant Design、esbuild | 登录表单与安全控制台 |
| 存储 | Node.js SQLite、crypto | 私有配置持久化与加密 |
| 可选服务 | Java 21+、天爱 SDK | 内置验证码服务 |
| 安装管理 | Bash、Python 3、Docker Compose | 安装、升级与卸载 |

```text
├── index.js          # 官方扩展入口
├── login/            # 登录引擎：验证码挑战与二次验证
├── ui/               # 登录表单组件（form.jsx），构建到 form.js 与 client/
├── limits/           # 限流与资源保护引擎
├── captcha/          # 验证码适配器
├── settings/         # 安全控制台、路由与存储
├── runtime/          # 内置天爱运行管理
├── scripts/          # 安装、注册及构建辅助
├── services/tianai/  # 内置天爱服务源码与可复现构建
├── examples/         # Docker Compose 示例
├── docs/             # 安装、厂商配置与架构说明
├── tools/            # 发布检查、CI、代码规范与归档工具
└── test/             # 单元、浏览器及安装器测试
```

模块边界、登录流程与特权模型见 [架构说明](docs/architecture.zh-CN.md)。

---

## 🧪 构建与测试

在已安装依赖的扩展仓库执行 `npm run build` 构建。设置 `ELECTERM_WEB_DIR` 为已构建的兼容官方宿主路径后，可运行：

```bash
npm ci --prefix tools/test   # 仅测试使用的依赖，主机安装不会下载
npm test
npm run test:browser
npm run test:installer
npm ci --prefix tools/lint && npm run lint
```

浏览器测试需要 Chromium 与 OpenSSL，商业接口使用模拟应答而非真实账户。`npm run test:runtime` 启动真实的天爱 Java 服务，内置 JAR 可由源码逐字节复现。代码规范使用 ESLint 与 Ruff。安装器单元测试模拟系统调用；`tools/ci/integration/run.sh` 在一次性容器中运行真实的安装器、sudo、systemd、Nginx 与 Docker。GitHub Actions 对每次推送在 AMD64 与 ARM64 上运行上述全部测试，只有全部通过的提交才会发布，详见 [AGENTS.md](AGENTS.md)。

---

## 🗺️ 路线图

统一限流与资源保护已在 v0.12.0 发布，见[限流与资源保护](docs/rate-limiting.zh-CN.md)；v0.13.0 是一次质量版本，修复了登录路径上的安全与性能问题并清理了仓库；v0.14.0 加快了验证码加载，并在安装与更新前校验发布签名，见[性能说明](docs/performance.zh-CN.md)与[发布签名](docs/install.zh-CN.md#发布签名)；v0.14.1 修复了反向代理真实 IP 识别、支持 `docker run` 容器，并明确了商业验证码的[登录域名规则](docs/providers.zh-CN.md#登录域名与多域名)；v0.14.2 重整了管理菜单，使在线更新与 Nginx 修复授权相互独立，并增加了完整的备份、恢复与卸载；v0.15.0 让每项验证码独立计时与重试，修复了控制台中的商业验证码测试，并以每个会话一次的密码验证取代每次修改时的重复输入；v0.15.1 完善了源码与 Docker 部署在面板主机上的 Nginx 一键修复；v0.16.0 让修复过程与结果在重启和重新登录之后仍然清楚可见，准确说明商业验证码的失败原因，并可在宿主机[更换不可用的登录验证码](docs/install.zh-CN.md#没有可用的登录验证码)；v0.16.1 让菜单与命令先显示域名和后端地址、按编号选择部署，修复了只更换一个平台时的失败，并可用命令[启用、停用或临时停用登录验证码](docs/install.zh-CN.md#用命令启用停用与恢复登录验证码)；v0.16.2 修正了站点以 HTTP 5xx 应答时反向代理验证的误判，无法确认的修复会回滚并核对；v0.16.3 让反向代理之后的访客各自计算登录等待，使更严格的设置对[已登录的会话](docs/install.zh-CN.md#修改设置后的登录会话)生效，并分项说明商业验证码的状态。后续计划见[路线图](docs/roadmap.zh-CN.md)。

---

## 📄 许可证与来源

本项目使用 [MIT License](LICENSE)，保留原始 Electerm 示例许可；内置的天爱 SDK、天爱 Java 库及其他第三方组件的许可见 [第三方组件声明](THIRD_PARTY_NOTICES.md)。

基于 [Electerm Web](https://github.com/electerm/electerm-web)、[官方登录 MFA 扩展示例](https://github.com/electerm/electerm-web-login-mfa) 以及 [Electerm Web Plus](https://github.com/nljie1103/electerm-web-plus) 开发，属于独立第三方扩展。相关上游接口见 [PR #39](https://github.com/electerm/electerm-web/pull/39)、[PR #41](https://github.com/electerm/electerm-web/pull/41) 和 [PR #43](https://github.com/electerm/electerm-web/pull/43)。

[参与贡献](CONTRIBUTING.md) · [安全漏洞报告](SECURITY.md) · [版本发布](https://github.com/nljie1103/electerm-web-captcha-plus/releases)
