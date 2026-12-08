<div align="center">

# 🛡️ Electerm Web CAPTCHA Plus

**为原版 Electerm Web 提供独立的登录安全扩展。**

面向自托管 Electerm Web 的部署管理员，
在保留官方终端与登录界面的同时，按需增加验证码、二次验证和访问防护。

[![Version](https://img.shields.io/badge/version-v0.5.6-7356d8?style=for-the-badge)](https://github.com/nljie1103/electerm-web-captcha-plus/releases/tag/v0.5.6)
[![License](https://img.shields.io/badge/license-MIT-2da44e?style=for-the-badge)](LICENSE)
[![Node.js](https://img.shields.io/badge/Node.js-24%2B-339933?style=for-the-badge&logo=nodedotjs&logoColor=white)](https://nodejs.org/)

**简体中文** · [English](README_en.md)

[安装指南](docs/install.zh-CN.md) · [验证码申请](docs/providers.zh-CN.md) · [版本发布](https://github.com/nljie1103/electerm-web-captcha-plus/releases)

</div>

---

## ✨ 功能特性

| 功能 | 说明 |
|:---|:---|
| 🧩 **多种验证码** | 支持本地字符、ALTCHA、内置天爱及商业验证码，多选时全部通过 |
| 🔐 **二次验证** | 邮箱 OTP、TOTP 身份验证器，可选择全部通过或二选一，支持一次性恢复码 |
| 🌐 **访问防护** | 可信 IP 来源、白名单、单 IP 临时封禁与全局暂停登录 |
| ⚙️ **可视化管理** | 中英文安全控制台、统一保存、独立验证测试、隐藏字段按需查看 |
| 💾 **持久化配置** | 加密保存密钥、安全审计、配置恢复及 TOTP 防重放 |
| 📦 **安装管理** | 源码与标准官方 Docker Compose 的安装、升级、状态查询和卸载 |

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

---

## 💻 系统要求

| 部署方式 | 前置条件 |
|:---|:---|
| 源码部署 | 已构建、支持登录扩展接口的 Electerm Web，Node.js 24+、npm |
| Docker Compose | 官方 `zxdong262/electerm-web` 镜像、Docker Engine 与兼容的 Compose |
| 安装管理器 | Linux/macOS、Bash、Python 3、Git、tar |
| 内置天爱（可选） | Java 21+，可通过安装器的 `--tianai` 准备运行时 |

已验证的宿主基线为 Electerm Web 6.3.6（`0ea3040`）。原生设置菜单要求包含 [官方 PR #43](https://github.com/electerm/electerm-web/pull/43)（`f9bca38` 或兼容后续版本）；旧版兼容宿主可直接访问安全控制台。本地字符与旧版滑块需要可用的 canvas 二进制及字体。

当前为开发预览版。Docker 6.3.6 已完成真实安装、卸载及升级启动测试；正式生产验收与真实商业账号验证尚未完成。

---

## 🚀 快速安装

> **安装前：** 备份宿主持久化数据及扩展配置目录（包含 `settings.sqlite`、`settings.key`），保留主机恢复权限。启用 `ENABLE_AUTH=1`、设置强 `SERVER_PASS`；HTTPS 反向代理时填写准确的 HTTPS `PUBLIC_ORIGIN`（无路径及末尾斜杠），本地 HTTP 时留空。不要直接在公网开放未验证的服务。

下载 [v0.5.6](https://github.com/nljie1103/electerm-web-captcha-plus/releases/tag/v0.5.6)：

```bash
git clone --branch v0.5.6 --depth 1 https://github.com/nljie1103/electerm-web-captcha-plus.git
cd electerm-web-captcha-plus
```

### 源码部署

停止宿主服务，以实际运行用户执行；将示例路径替换为真实宿主目录。

```bash
./install.sh source install --host /opt/electerm-web --stopped
```

安装完成后启动原宿主。若由 systemd 管理，可以用 `--systemd electerm-web.service` 替代 `--stopped`，指定真实服务名称。

### 官方 Docker Compose

要求已有标准官方 Compose 配置，使用持久化的 `/home/electerm/data` 数据卷与对应的 `DB_PATH`，且已启用认证。将示例路径替换为实际 Compose 文件。

```bash
./install.sh docker install --compose-file /opt/electerm/docker-compose.yml
```

安装器保留官方镜像和数据卷，生成独立 Compose override 并重建选定服务。以后手动执行 Compose 操作时须附加该 override，否则重建容器时不会加载扩展。直接 `docker run` 与复杂自定义配置需要手动适配。

新建部署请参考 [Compose 示例](examples/docker-compose.yml) 和 [环境变量示例](examples/docker.env.example)。

安装、升级、状态查询、卸载及故障回退的完整命令见 **[中文安装指南](docs/install.zh-CN.md)**。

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

默认无需先启用验证码即可进入后台。保存配置后立即应用到新登录流程，不必重启宿主；已登录会话保持有效，旧挑战、回执及未完成的二次验证失效。

| 环境变量 | 用途 |
|:---|:---|
| `ENABLE_AUTH` / `SERVER_PASS` | 官方宿主认证与管理员密码 |
| `PUBLIC_ORIGIN` | HTTPS 反向代理的真实来源 |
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

扩展配置目录默认是 `DB_PATH/captcha-plus`，可通过 `CAPTCHA_SETTINGS_DIR` 指定其他绝对私有路径（宿主进程可写、权限 0700，不得位于静态资源目录）。升级前停机备份整个目录；卸载保留原宿主及扩展数据，但不再提供额外登录保护。配置库与 Plus 独立，不自动迁移。

- 常规配置接口不返回密钥原值；查看单个隐藏字段必须重新验证管理员密码，并记录不含原值的审计。30 秒、切换栏目或窗口失焦时自动隐藏，剪贴板不会自动清空。
- 商业验证码脚本需要信任供应商；控制台加载原生 SDK 后，应刷新页面再进行敏感操作。验证码由服务端核验，不能用测试密钥保护生产服务。
- 当前不保证多实例部署；会话撤销、白名单会话持续 IP 校验及宿主退避协调仍需官方接口支持，详见 [上游接口提案](docs/host-extension-api.md)。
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
├── captcha/          # 验证码适配器
├── settings/         # 安全控制台、路由与存储
├── runtime/          # 内置天爱运行管理
├── scripts/          # 安装、注册及构建辅助
├── examples/         # Docker Compose 示例
├── docs/             # 安装及厂商配置指南
└── test/             # 单元、浏览器及安装器测试
```

---

## 🧪 构建与测试

在已安装依赖的扩展仓库执行 `npm run build` 构建。设置 `ELECTERM_WEB_DIR` 为已构建的兼容官方宿主路径后，可运行：

```bash
npm test
npm run test:browser
npm run test:installer
```

浏览器测试需要 Chromium 与 OpenSSL，商业接口使用模拟应答而非真实账户。安装器专项测试中的 Docker 子进程采用模拟；真实镜像验收范围见各版本 [Release](https://github.com/nljie1103/electerm-web-captcha-plus/releases)。

---

## 📄 许可证与来源

本项目使用 [MIT License](LICENSE)，保留原始 Electerm 示例许可及 [天爱 SDK 原始许可](assets/tianai/LICENSE)。

基于 [Electerm Web](https://github.com/electerm/electerm-web)、[官方登录 MFA 扩展示例](https://github.com/electerm/electerm-web-login-mfa) 以及 [Electerm Web Plus](https://github.com/nljie1103/electerm-web-plus) 开发，属于独立第三方扩展。相关上游接口见 [PR #39](https://github.com/electerm/electerm-web/pull/39)、[PR #41](https://github.com/electerm/electerm-web/pull/41) 和 [PR #43](https://github.com/electerm/electerm-web/pull/43)。

[问题反馈](https://github.com/nljie1103/electerm-web-captcha-plus/issues) · [版本发布](https://github.com/nljie1103/electerm-web-captcha-plus/releases)
