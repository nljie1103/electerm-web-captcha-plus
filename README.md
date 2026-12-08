<div align="center">

# Electerm Web CAPTCHA Plus

**为官方 Electerm Web 提供独立的登录安全扩展**

[![Version](https://img.shields.io/badge/version-v0.5.6-blue)](https://github.com/nljie1103/electerm-web-captcha-plus/releases/tag/v0.5.6)
[![License](https://img.shields.io/badge/license-MIT-green)](LICENSE)
[![Node.js](https://img.shields.io/badge/Node.js-24%2B-green)](https://nodejs.org/)

简体中文 · [English](README_en.md)

[快速安装](#快速安装) · [安装指南](docs/install.zh-CN.md) · [验证码申请教程](docs/providers.zh-CN.md) · [版本发布](https://github.com/nljie1103/electerm-web-captcha-plus/releases)

</div>

---

基于官方 Electerm Web 登录扩展接口，将 Electerm Web Plus 的验证码能力拆分为独立扩展。保持原版登录页面和终端，不修改宿主认证源码，不包含多用户功能。

**当前版本：v0.5.6（开发预览版）。** 新增源码与官方 Docker Compose 安装管理器；原有安全控制台和验证功能保持不变。

支持字符验证码、ALTCHA、天爱、腾讯云、极验 GT4、Cloudflare Turnstile、hCaptcha、Google reCAPTCHA Enterprise，以及为官方示例保留的旧版滑块。

`CAPTCHA_TYPE=image,altcha` 可同时启用多个类型。所有选中验证码必须通过，失败的单项可以独立重试。邮箱与 TOTP 可同时启用；`MFA_MODE=all` 要求全部通过，`any` 允许二选一。

[商业验证码密钥申请教程](docs/providers.zh-CN.md) · [English guide](docs/providers.md)

## 核心功能

| 模块 | 功能 |
| --- | --- |
| 验证码 | 字符、ALTCHA、内置天爱、五种商业验证码、兼容旧版滑块；支持多选组合 |
| 二次验证 | 邮箱 OTP、TOTP 身份验证器、一次性恢复码 |
| 访问防护 | IP 白名单、IP 临时封禁、全局暂停登录 |
| 安全控制台 | 中英文界面、主题记忆、跨栏目批量保存、密钥按需查看、独立验证测试 |
| 数据管理 | 加密配置持久化、安全审计、历史配置恢复 |
| 安装管理 | 源码和标准官方 Docker Compose 安装、升级、查询、卸载；不修改官方源码 |

## 快速安装

安装前先备份宿主数据。以下命令适用于 Linux/macOS，安装管理器需要 Bash、Python 3、Git 和 tar。

```bash
git clone --branch v0.5.6 --depth 1 https://github.com/nljie1103/electerm-web-captcha-plus.git
cd electerm-web-captcha-plus
```

### 源码部署

已有官方宿主且已停止服务（需要 Node.js 24+ 与 npm）：

```bash
./install.sh source install --host /opt/electerm-web --stopped
```

也可使用 `--systemd electerm-web.service` 替代 `--stopped`，按实际服务名自动停启。

### 官方 Docker Compose

已有标准官方 Compose 部署（需 Docker 与 Compose）：

```bash
./install.sh docker install --compose-file /opt/electerm/docker-compose.yml
```

安装器使用原官方镜像，在原 Compose 文件旁生成独立 override，并保留数据卷。后续手动 Compose 操作须同时加载该 override。新建部署可参考 [Compose 示例](examples/docker-compose.yml) 与 [环境变量示例](examples/docker.env.example)。直接使用 docker run 的容器及复杂自定义配置需要手动适配。

安装器支持 `install`、`upgrade`、`status` 和 `uninstall`，可添加 `--tianai` 安装可选 Java 运行环境。完整参数、数据备份、升级与卸载命令见 **[中文安装管理指南](docs/install.zh-CN.md)**。

### 安装后的入口

登录官方 Electerm Web → 设置 → 登录安全。支持原生菜单的宿主会在新标签页打开安全控制台；旧版兼容宿主直接访问 `/captcha-settings/`（如有 BASE_PATH 则加上前缀）。

## 兼容性与手动安装

要求 Node.js 24+、已构建且支持官方登录扩展接口的 Electerm Web（测试基线 6.3.6 / `0ea3040`）。无需修改宿主源码或启动额外容器。原生菜单需要已合并 [官方 PR #43](https://github.com/electerm/electerm-web/pull/43) 的宿主（提交 `f9bca38` 或兼容的更新版本）；旧宿主仍可直接访问后台，若需要新菜单则须安装或构建新版官方宿主。

停止宿主并备份配置后，在宿主同级目录执行：

```sh
git clone --branch v0.5.6 --depth 1 https://github.com/nljie1103/electerm-web-captcha-plus.git && cd electerm-web-captcha-plus && npm ci --include=dev && node scripts/manage-host.js install /absolute/path/to/electerm-web
```

替换最后的路径为宿主实际目录。安装器仅在不存在 `config.js` 时创建注册文件；如果已有自定义配置，则保留原文件，并提示手动将扩展添加至现有数组。不要删除其他扩展：

```js
import { createExtension } from '../electerm-web-captcha-plus/index.js'
export const extensions = [createExtension()]
```

宿主保持 `ENABLE_AUTH=1` 和私有强密码 `SERVER_PASS`。HTTPS 反向代理时设置正确的 HTTPS `PUBLIC_ORIGIN`（无路径及末尾斜杠）；本地 HTTP 时留空。重启后登录并打开管理页。全部启动配置见 [.env.example](.env.example)。

升级前停机、备份配置数据库与密钥，在原扩展目录执行 `git fetch --tags && git checkout v0.5.6 && npm ci --include=dev`，然后重启宿主。卸载执行 `node scripts/manage-host.js uninstall /absolute/path/to/electerm-web`，仅移除安装器生成的注册文件，自定义配置需要手动删除本扩展注册。数据库、密钥、终端数据全部保留。卸载后扩展认证不再生效，请保留宿主认证及受控访问，避免在公网直接操作。

天爱为可选功能：安装扩展不再自动下载 Java。需要天爱时先安装 Java 21+ 或执行 `npm run setup` 准备校验过的私有运行时。内置 JAR 在启用或测试天爱时启动，不需要独立容器。字符与旧版滑块需要受支持的 canvas 二进制和字体。详见[天爱配置](services/tianai/README.md)。

## 可视化后台

默认使用宿主 DB_PATH 下的 captcha-plus 私有子目录，也可在宿主环境设置 `CAPTCHA_SETTINGS_DIR=/var/lib/electerm-captcha`（必须是绝对的、持久化的私有目录，宿主进程可写，权限 0700；不能放在静态资源目录下）。继续启用 `ENABLE_AUTH=1` 并设置强登录密码。即使初始未启用任何验证码，后台仍可使用。

登录 Electerm Web 后，在支持新接口的宿主中点击 **设置 → 登录安全**，自动在新标签页打开独立后台，无需手动注册菜单。旧宿主仍可直接访问 `/captcha-settings/`；如果设置了 `BASE_PATH=/terminal`，则打开 `/terminal/captcha-settings/`。不需要第二套登录账号。

后台支持多个验证码、内置天爱、IP 白名单、单 IP 临时封禁、全局暂停登录、厂商参数与隐藏字段逐项查看、SMTP 实际发送测试、邮箱绑定、TOTP 绑定二维码、一次性恢复码、安全审计、独立验证码测试、配置检查及恢复上一版。商业验证码默认在管理页面加载官方原生 SDK，测试前提示信任风险；测试后应刷新页面再执行敏感操作。天爱仍使用受限本地 iframe，无额外隔离容器。配置格式检查不等于真实厂商验证。

密钥加密保存，常规读取不返回原值；留空保持原值，可显式清除。原本隐藏的字段默认仍隐藏；已登录且重新验证宿主密码后，可逐项查看和复制部署参数、环境变量或网页保存的厂商密钥、SMTP 密码及 TOTP 密钥。查看记入不含原值的审计记录，30 秒后、切换栏目或窗口失焦时自动隐藏；剪贴板不会自动清空。商业 SDK 加载后须刷新页面才能继续敏感操作。修改需重新输入当前登录密码，新绑定邮箱及 TOTP 需确认验证码。**保存后立即生效，无需重启宿主。** 已登录会话保持有效，旧验证码挑战、验证回执及未完成的二次验证失效。恢复码可在启用 TOTP 后生成。

请始终保留主机恢复权限，保持同一个配置目录持久挂载。停机备份整个目录（包括 `settings.sqlite` 和 `settings.key`）。密钥丢失时从备份恢复，不要直接删除数据库或在公网取消配置目录以绕过认证。本扩展的配置库与 Plus 独立，不会自动迁移旧库。

## v0.5.6 — 安装管理器

新增适用于 Linux/macOS 的源码及官方 Docker Compose 安装管理器，支持安装、升级、状态查询、卸载、可选天爱运行时、暂存构建和旧版本备份。保留官方源码、镜像及持久化数据，不覆盖自定义配置。详见[安装管理指南](docs/install.zh-CN.md)。

## v0.5.5 — 隐藏字段逐项查看

保持所有原本隐藏的字段默认隐藏，共用当前管理员密码按需查看单个字段并复制。部署参数仍为只读。查看接口限制固定字段白名单，校验宿主会话、请求来源、密码与配置版本，并保留限流及不含原值的审计记录；常规读取仍不返回隐藏值。商业验证码原生 SDK 的信任边界不变，测试后须刷新页面。

## v0.5.4 — 全局保存与双语变量说明

所有栏目共用底部保存栏的管理员密码，一次提交全部草稿，保存成功后清空密码。未满足保存条件及密码错误时明确提示；14 个部署变量提供双语说明。保持原有服务端认证及密钥隐藏规则。

## v0.5.3 — 接入官方设置扩展接口

自动注册 [官方 PR #43](https://github.com/electerm/electerm-web/pull/43) 提供的中英文登录安全菜单，仅在经过认证的持久化管理后台可用时注册。保留旧宿主直接访问方式，使用现有会话与 BASE_PATH，不修改宿主源码，也不需要手动配置菜单。

## v0.5.2 — 持久化安全与资源管理

启用 TOTP 强制使用持久化私有配置库；普通宿主安装自动创建，显式传入自定义环境的调用者须提供 CAPTCHA_SETTINGS_DIR。内置天爱 Java 在五分钟没有厂商操作后退出，下次需要时自动启动；没有额外容器。新增“部署环境”栏目，仅显示允许的宿主参数和运行状态，隐藏密码、令牌、私有路径。可执行 `npm run test:runtime` 验证真实 Java 生命周期。

会话撤销、白名单会话持续 IP 校验、宿主固定退避协调仍需要官方新增接口，详见[上游接口提案](docs/host-extension-api.md)。提案不是已实现的宿主 API。

## v0.5.1 — 安全控制台界面

重新设计管理后台，提供五个导航栏目、已保存策略概览、响应式卡片、主题与语言记忆、统一确认弹窗以及跨栏目保留配置草稿。不修改服务端认证和验证码核验逻辑。

## v0.5.0 — 同步 Plus .72

同步基线 [Plus 6.3.6-plus.72](https://github.com/nljie1103/electerm-web-plus/commit/99667c8172daafbaaafae2b0c296789f0c3d9309)。修复二次验证到期、邮件限流后的验证码重试、后台测试请求取消及配置版本一致性。启用持久化设置时，TOTP 已使用时间步保存在 SQLite 中。保留现有加密配置、邮箱/TOTP 重新确认和敏感操作重新验证。

维护时在安装依赖后执行 `python3 scripts/check-plus-sync.py /path/to/electerm-web-plus`，检查共享登录组件、样式及后端模块与固定基线一致；独立管理页保留自己的适配，不再自动覆盖。

## 环境变量

| 分类 | 配置方式 |
| --- | --- |
| 宿主密码、认证、公开地址 | ENABLE_AUTH、SERVER_PASS、PUBLIC_ORIGIN；宿主管理 |
| 私有数据路径 | CAPTCHA_SETTINGS_DIR（默认 DB_PATH 下 captcha-plus）；宿主管理 |
| 可信 IP 来源和代理 | PLUS_LOGIN_IP_SOURCE、PLUS_TRUSTED_PROXY_IPS；宿主管理 |
| 天爱外部服务 | TIANAI_URL、TIANAI_TOKEN；可选，宿主管理 |
| 验证码类型、厂商密钥、邮箱、TOTP、白名单、登录封禁 | 登录后的管理页；环境变量也可作为默认值 |

完整字段、厂商参数见 [.env.example](.env.example)。

## 当前范围

- 旧版滑块仅校验拼图最终位置，不具备完整行为轨迹验证能力，仅作兼容用途，不建议单独保护公网登录。
- 天爱支持滑块拼图、旋转验证、滑动还原、文字点选及工作量证明的可视化多选，支持随机一种或全部通过。

- 采用官方宿主原生登录表单组件及中英文界面，不维护第二套 React 或终端。
- 验证码由服务端核验；全部验证通过、且宿主密码正确才允许建立会话。普通配置读取不下发密钥；仅经重新验证密码后按需查看。
- 商业厂商脚本运行在登录页面，必须信任供应商。实际商业密钥和域名仍需独立联调，不能用测试密钥生产上线。
- 支持独立的可视化管理页面、加密配置和恢复码。支持官方原生设置菜单注册，但独立后台仍在新标签页打开，不是嵌入式原生 React 页面。挑战和限流保存在单进程内存中；TOTP 必须使用持久化安全配置，不再允许扩展退回内存防重放。不支持未经验证的多实例部署。宿主固定退避和会话由官方接口控制，扩展 429 响应仍可能被宿主计入失败退避。
- 宿主的自身安全性与本扩展独立；保持主机恢复权限，先测试再启用。

## 测试

设定 `ELECTERM_WEB_DIR` 指向已构建的官方宿主，运行 `npm test`、`npm run test:browser`；安装器专项测试运行 `npm run test:installer`。浏览器测试使用隔离数据和本地 TLS SMTP。商业接口使用模拟应答，非真实账户验证。

## 来源与许可

MIT，保留官方示例许可及天爱 SDK 原始许可。源于 [PR #39](https://github.com/electerm/electerm-web/pull/39)、[官方示例](https://github.com/electerm/electerm-web-login-mfa) 和 [Electerm Web Plus](https://github.com/nljie1103/electerm-web-plus)。
