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

在宿主环境配置 `ENABLE_AUTH=1`、私有强密码 `SERVER_PASS`、HTTPS 站点的 `PUBLIC_ORIGIN` 和 `CAPTCHA_TYPE=image,altcha`。全部配置项见 [.env.example](.env.example)。天爱需要部署[私有配套服务](services/tianai/README.md)。

## 可视化后台

在宿主环境设置 `CAPTCHA_SETTINGS_DIR=/var/lib/electerm-captcha`（必须是绝对的、持久化的私有目录，宿主进程可写，权限 0700；不能放在静态资源目录下）。继续启用 `ENABLE_AUTH=1` 并设置强登录密码。即使初始未启用任何验证码，后台仍可使用。

登录 Electerm Web 后打开 `/captcha-settings/`；如果设置了 `BASE_PATH=/terminal`，则打开 `/terminal/captcha-settings/`。不需要第二套登录账号。

后台支持多个验证码的选择、厂商参数、邮件绑定、TOTP 密钥生成与绑定、一次性恢复码、配置格式检查及恢复上一版。配置检查并非真实厂商线上验证；后台不会加载第三方验证码脚本。

密钥加密保存，已保存密钥不会返回浏览器；留空保持原值，可显式清除。修改需重新输入当前登录密码，新绑定邮箱及 TOTP 需确认验证码。**保存后立即生效，无需重启宿主。** 已登录会话保持有效，旧验证码挑战、验证回执及未完成的二次验证失效。恢复码可在启用 TOTP 后生成。

请始终保留主机恢复权限，保持同一个配置目录持久挂载。停机备份整个目录（包括 `settings.sqlite` 和 `settings.key`）。密钥丢失时从备份恢复，不要直接删除数据库或在公网取消配置目录以绕过认证。本扩展的配置库与 Plus 独立，不会自动迁移旧库。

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
