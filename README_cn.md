# Electerm Web CAPTCHA Plus

[English](README.md)

基于官方 Electerm Web 登录扩展接口，将 Electerm Web Plus 的验证码能力拆分为独立扩展。保持原版登录页面和终端，不修改宿主认证源码，不包含多用户功能。

**当前为开发预览版。**

支持字符验证码、ALTCHA、天爱、腾讯云、极验 GT4、Cloudflare Turnstile、hCaptcha、Google reCAPTCHA Enterprise，以及为官方示例保留的旧版滑块。

`CAPTCHA_TYPE=image,altcha` 可同时启用多个类型。所有选中验证码必须通过，失败的单项可以独立重试。邮箱与 TOTP 可同时启用；`MFA_MODE=all` 要求全部通过，`any` 允许二选一。

[商业验证码密钥申请教程](docs/providers.zh-CN.md) · [English guide](docs/providers.md)

## 安装

使用 Node.js 24+ 和支持登录扩展的官方 Electerm Web（已测试 6.3.6）。将本扩展克隆至宿主同级目录：

```sh
git clone https://github.com/nljie1103/electerm-web-captcha-plus.git
cd electerm-web-captcha-plus
npm ci
npm run build
```

宿主 `config.js` 注册：

```js
import { createExtension } from '../electerm-web-captcha-plus/index.js'

export const extensions = [createExtension()]
```

在宿主环境配置 `ENABLE_AUTH=1`、私有强密码 `SERVER_PASS`、HTTPS 站点的 `PUBLIC_ORIGIN` 和 `CAPTCHA_TYPE=image,altcha`。全部配置项见 [.env.example](.env.example)。天爱已内置：正常执行 npm ci 时自动检查 Java 21 或安装校验过的私有 Java 运行时，启用或测试天爱时启动内置服务，无需独立容器。已有外部服务配置仍可使用，详见[天爱配置](services/tianai/README.md)。

## 可视化后台

默认使用宿主 DB_PATH 下的 captcha-plus 私有子目录，也可在宿主环境设置 `CAPTCHA_SETTINGS_DIR=/var/lib/electerm-captcha`（必须是绝对的、持久化的私有目录，宿主进程可写，权限 0700；不能放在静态资源目录下）。继续启用 `ENABLE_AUTH=1` 并设置强登录密码。即使初始未启用任何验证码，后台仍可使用。

登录 Electerm Web 后打开 `/captcha-settings/`；如果设置了 `BASE_PATH=/terminal`，则打开 `/terminal/captcha-settings/`。不需要第二套登录账号。

后台支持多个验证码、内置天爱、IP 白名单、单 IP 临时封禁、全局暂停登录、厂商参数与已保存密钥查看、SMTP 实际发送测试、邮箱绑定、TOTP 绑定二维码、一次性恢复码、安全审计、独立验证码测试、配置检查及恢复上一版。商业脚本只在不透明来源的测试 iframe 中运行，本地验证码使用有严格 CSP 的可信本地测试页面。配置格式检查不等于真实厂商验证。

密钥加密保存，常规读取不返回原值；留空保持原值，可显式清除。已保存的商业厂商密钥只能在已登录且重新验证宿主密码后查看，操作记入审计。修改需重新输入当前登录密码，新绑定邮箱及 TOTP 需确认验证码。**保存后立即生效，无需重启宿主。** 已登录会话保持有效，旧验证码挑战、验证回执及未完成的二次验证失效。恢复码可在启用 TOTP 后生成。

请始终保留主机恢复权限，保持同一个配置目录持久挂载。停机备份整个目录（包括 `settings.sqlite` 和 `settings.key`）。密钥丢失时从备份恢复，不要直接删除数据库或在公网取消配置目录以绕过认证。本扩展的配置库与 Plus 独立，不会自动迁移旧库。

## v0.3.0 同步 Plus 6.3.6-plus.70

密码框右侧箭头登录；验证通过前不可提交。多验证码支持独立验证、重试和状态卡片。封禁默认关闭，支持独立设置失败次数、统计窗口及封禁时间；封禁不主动断开现有会话。IP 白名单仅跳过验证码和 MFA，仍需正确宿主密码，可信代理配置必须由主机管理。未设置天爱服务地址和密钥时使用内置服务，启动失败不保存新认证策略。

宿主仍保留自身固定登录退避，扩展封禁通过官方 beforePassword 接口处理其可见的登录请求；宿主先行拒绝的请求不会进入扩展计数。独立扩展不是完整 Plus，当前官方没有原生设置页注册、会话撤销或多用户权限接口，现有会话及原版退避仍由宿主管理。商业厂商真实验证以及商业验证码与 ALTCHA 同时进行独立后台测试仍需验收；生产使用前逐个测试厂商。完整的登录组合不受后台测试 iframe 布局限制。

## v0.4.0：以 Plus 源码为母版

固定同步基线 [Plus 6.3.6-plus.70](https://github.com/nljie1103/electerm-web-plus/commit/930784dc6acb281f4ee96b15b2d2797bff94d0c9)。登录表单、验证码组件、状态卡片、登录文案、React/Ant Design 安全设置页及 Stylus 样式均来自 Plus 源码，保留必要的官方宿主 API 适配。字符验证码先独立核验后允许登录，正常状态不显示刷新按钮。旧 HTML 后台已删除；仍通过 `/captcha-settings/` 使用新页面。

维护时执行 `python3 scripts/check-plus-sync.py /path/to/electerm-web-plus`，要求 Plus 检出指定基线并安装构建依赖。检查在临时目录重新生成 UI，逐文件比较源码、样式和公共后端模块。升级母版时显式更新固定 commit 和适配脚本，再执行构建、单元及浏览器回归。

官方宿主的扩展接口只传递 React、Input、Button，其他登录控件由适配层渲染；后台独立加载相同版本的 Ant Design。保留旧版滑块兼容、既有加密配置、敏感操作的重新验证，以及商业验证码的隔离测试框架。恢复历史配置如需重新确认邮箱或 TOTP，会提示补充验证。宿主自身负责会话、退出登录及原生退避；不能承诺原生设置入口、会话 IP 绑定或主动撤销会话与 Plus 完全等价。真实商业账户、混合商业/ALTCHA 后台测试及完整登录封禁专项仍需独立验收。

## 当前范围

- 旧版滑块仅校验拼图最终位置，不具备完整行为轨迹验证能力，仅作兼容用途，不建议单独保护公网登录。
- 天爱支持滑块拼图、旋转验证、滑动还原、文字点选及工作量证明的可视化多选，支持随机一种或全部通过。

- 采用官方宿主原生登录表单组件及中英文界面，不维护第二套 React 或终端。
- 验证码由服务端核验；全部验证通过、且宿主密码正确才允许建立会话。密钥不下发到浏览器。
- 商业厂商脚本运行在登录页面，必须信任供应商。实际商业密钥和域名仍需独立联调，不能用测试密钥生产上线。
- 支持独立的可视化管理页面、加密配置和恢复码。原版设置菜单暂未提供扩展入口。挑战和限流保存在单进程内存中，不支持未经验证的多实例部署。
- 宿主的自身安全性与本扩展独立；保持主机恢复权限，先测试再启用。

## 测试

设定 `ELECTERM_WEB_DIR` 指向已构建的官方宿主，运行 `npm test`、`npm run test:browser`。浏览器测试使用隔离数据和本地 TLS SMTP。商业接口使用模拟应答，非真实账户验证。

## 来源与许可

MIT，保留官方示例许可及天爱 SDK 原始许可。源于 [PR #39](https://github.com/electerm/electerm-web/pull/39)、[官方示例](https://github.com/electerm/electerm-web-login-mfa) 和 [Electerm Web Plus](https://github.com/nljie1103/electerm-web-plus)。
