# Electerm Web CAPTCHA Plus

[English](README.md)

基于官方 Electerm Web 登录扩展接口，将 Electerm Web Plus 的验证码能力拆分为独立扩展。保持原版登录页面和终端，不修改宿主认证源码，不包含多用户功能。

**当前为开发预览版。**

支持字符验证码、ALTCHA、天爱、腾讯云、极验 GT4、Cloudflare Turnstile、hCaptcha、Google reCAPTCHA Enterprise，以及为官方示例保留的旧版滑块。

`CAPTCHA_TYPE=image,altcha` 可同时启用多个类型。所有选中验证码必须通过，失败的单项可以独立重试。邮箱与 TOTP 可同时启用；`MFA_MODE=all` 要求全部通过，`any` 允许二选一。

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

在宿主环境配置 `ENABLE_AUTH=1`、私有强密码 `SERVER_PASS`、HTTPS 站点的 `PUBLIC_ORIGIN` 和 `CAPTCHA_TYPE=image,altcha`。全部配置项见 [.env.example](.env.example)。天爱需要部署[私有配套服务](services/tianai/README.md)。

## 当前范围

- 采用官方宿主原生登录表单组件及中英文界面，不维护第二套 React 或终端。
- 验证码由服务端核验；全部验证通过、且宿主密码正确才允许建立会话。密钥不下发到浏览器。
- 商业厂商脚本运行在登录页面，必须信任供应商。实际商业密钥和域名仍需独立联调，不能用测试密钥生产上线。
- 当前通过环境变量配置，后台设置菜单、持久化密钥管理、恢复码尚未完整迁移。挑战和限流保存在单进程内存中，不支持未经验证的多实例部署。
- 宿主的自身安全性与本扩展独立；保持主机恢复权限，先测试再启用。

## 测试

设定 `ELECTERM_WEB_DIR` 指向已构建的官方宿主，运行 `npm test`、`npm run test:browser`。浏览器测试使用隔离数据和本地 TLS SMTP。商业接口使用模拟应答，非真实账户验证。

## 来源与许可

MIT，保留官方示例许可及天爱 SDK 原始许可。源于 [PR #39](https://github.com/electerm/electerm-web/pull/39)、[官方示例](https://github.com/electerm/electerm-web-login-mfa) 和 [Electerm Web Plus](https://github.com/nljie1103/electerm-web-plus)。
