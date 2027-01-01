<div align="center">

# 商业验证码申请教程

**Electerm Web CAPTCHA Plus · 五种商业验证码配置指南**

[返回项目首页](../README.md) · [English guide](providers.md) · [English README](../README_en.md) · [扩展安装与配置](../README.md)

</div>

---

## 📖 开始之前

本教程适用于当前正式版本。申请步骤依据供应商公开文档整理（2026-12-03；2026-12-07 复核主要官方入口），并与项目实际服务端字段核对；未使用真实商业账户完成全流程联调。各供应商的套餐、地区资格、实名审核和免费额度可能变化，请在控制台确认费用，不默认开通付费服务。

先启用密码登录并保留主机恢复权限。准备一个实际 HTTPS 登录域名，在代理后固定 `PUBLIC_ORIGIN`（例如 `https://login.example.com`）；使用多个域名前请先阅读[登录域名与多域名](#登录域名与多域名)。下文域名仅作示例。供应商后台填写域名时通常只填主机名，不带协议、路径及端口。

| 服务 | 配置值 | 官方入口 |
|:---|:---|:---|
| Cloudflare Turnstile | `turnstile` | [Cloudflare 控制台](https://dash.cloudflare.com/) |
| Google reCAPTCHA | `recaptcha` | [Google Cloud 控制台](https://console.cloud.google.com/) |
| hCaptcha | `hcaptcha` | [hCaptcha 控制台](https://dashboard.hcaptcha.com/) |
| 腾讯云验证码 | `tencent` | [验证码控制台](https://console.cloud.tencent.com/captcha) |
| 极验 GT4 | `geetest` | [官方申请指引](https://docs.geetest.com/gt4/overview/guide/beginner) |

无需申请密钥的本地方案见[登录验证配置](../README.md)和[天爱部署指南](../services/tianai/README.md)。

上述商业服务与本地方案在 CAPTCHA Plus 的任意安装位置均可使用。内置天爱则不然：在宝塔面板会重置权限的目录树内它不受支持并保持禁用。详见[CAPTCHA Plus 与天爱的支持范围](compatibility.zh-CN.md)。

---

## 🛡️ Cloudflare Turnstile

1. 登录 Cloudflare 控制台，进入 Turnstile，新增 Widget。
2. 填写识别名称与实际登录主机名，建议选择 Managed 模式。
3. 创建后复制 Sitekey 与 Secret key；无需把域名 DNS 强制迁移到 Cloudflare。
4. 进入新 Widget 详情，确认 Hostname Management 中包含实际主机名；复制 Sitekey 和 Secret key，分别填入项目对应字段。
5. 在独立测试实例保存密钥、单独启用 Turnstile，保存后完成实际登录及服务端验证。Managed 模式可能自动通过，不保证出现图形挑战。

| 控制台字段 | 项目配置 |
|:---|:---|
| Sitekey | `TURNSTILE_SITE_KEY` |
| Secret key（秘密） | `TURNSTILE_SECRET_KEY` |
| 实际登录主机名 | `TURNSTILE_HOSTNAME` |

官方测试密钥不可用于项目正式保护。服务端校验有效票据、域名、`action=login` 和本次挑战 ID（cdata）。

[官方入门](https://developers.cloudflare.com/turnstile/get-started/) · [服务端验证](https://developers.cloudflare.com/turnstile/get-started/server-side-validation/)

---

## 🔐 Google reCAPTCHA（重点：完整申请步骤）

当前实现使用 Google Cloud 的 reCAPTCHA Enterprise API（部分新版控制台称为 Google Cloud Fraud Defense），采用 **网站 Checkbox 复选框**，不使用旧版 SiteVerify。一个网站密钥、一个云 API 密钥，二者不能混填。

### 第一步：新建或选择 Google Cloud 项目

1. 打开 [Google Cloud 项目管理](https://console.cloud.google.com/projectselector2/home/dashboard)，使用 Google 账号登录。
2. 点击「创建项目」，填写名称，例如 Electerm Login；记录项目 ID，而不是项目显示名称或纯数字项目编号。也可以在现有项目中操作。
3. 检查顶部项目选择器，后续启用 API、创建网站密钥、创建 API 密钥均须在**同一个项目**中完成。
4. 查看当前套餐、请求配额及结算要求，是否需要绑定付款方式以控制台为准。不要启用不需要的付费服务。

### 第二步：启用 reCAPTCHA Enterprise API

打开 [API 库中的 reCAPTCHA Enterprise API](https://console.cloud.google.com/apis/library/recaptchaenterprise.googleapis.com)，确认顶部是第一步的项目，点击「启用」。如果显示「管理」，说明已经启用。服务标识是 `recaptchaenterprise.googleapis.com`。

### 第三步：创建网站密钥（Site key）

1. 打开 [reCAPTCHA 管理页面](https://console.cloud.google.com/security/recaptcha)，点击创建密钥。
2. 显示名称可自行填写，例如 Electerm Web CAPTCHA Plus；平台选择网站 / Web。
3. 域名中添加实际登录页的主机名，例如 `login.example.com`。不要填写 `https://`、路径、端口、尾部斜杠或其他域名。保留域名校验。
4. 在额外设置（Next Step / Additional settings）打开 Will you use challenges?（是否使用挑战），选择复选框挑战的安全级别。创建后确认 Type 显示 Website · Checkbox，若显示 Website · Score 则不能用于当前组件。不要选择纯评分、Invisible 或策略挑战密钥。已有密钥应检查类型，不合适则创建新的。
5. 创建后进入密钥详情，复制网站密钥详情中的 ID（Key ID），填入项目的「网站密钥 ID（复选框）」。不要复制其下方的 Secret key；两者格式相似但用途不同。这不是旧版 secret key。

### 第四步：创建 Google Cloud API key（最容易漏掉）

1. 打开 [API 和服务 → 凭据](https://console.cloud.google.com/apis/credentials)，确认项目一致。
2. 点击「创建凭据」→「API 密钥」。如果先出现密钥配置页面，使用标准 API 密钥，不必绑定服务账号。
3. API 限制选择「限制密钥」，在服务列表选择 reCAPTCHA Enterprise API；保存。若列表没有该服务，返回第二步启用。
4. 应用限制：服务端有固定出站 IP 时设置 IP 地址限制；动态出站测试实例无法稳定使用 IP 限制，可先保留应用限制为无，但必须限制 API 范围并保护密钥。不要选择网站 HTTP Referrer，因为本项目由后端调用评估 API，而非浏览器。
5. 复制新 API key（通常以 AIza 开头），填入「谷歌云 API 密钥」。不要复制网站密钥、旧版 secret、OAuth 密钥或服务账户 JSON。

### 第五步：Electerm 配置对照

| Google 控制台 | Electerm 字段 | 示例（非真实密钥） |
|:---|:---|:---|
| 项目 ID | `RECAPTCHA_PROJECT_ID` | electerm-login-123 |
| Checkbox Key ID | `RECAPTCHA_SITE_KEY` | 网站密钥 |
| API 和服务 → 凭据 → API key | `RECAPTCHA_API_KEY` | AIza... |
| 网站主机名 | `RECAPTCHA_HOSTNAME` | login.example.com |
| 最低风险评分 | `RECAPTCHA_MIN_SCORE` | 0.5（可留空，默认 0.5） |

先在独立测试实例填写字段，仅选择 reCAPTCHA，检查配置并保存，重新打开登录页勾选复选框完成真实登录；确认服务端验证通过后再配置正式实例。评分阈值建议先保留默认值；官方复选框并不保证每次都出现图形题。

### 第六步：常见错误

| 现象 | 核查方向 |
|:---|:---|
| 无法保存 | 四个必填项，项目 ID 与项目编号区别，纯主机名，评分格式 |
| 网站密钥无效 / Invalid key type | 密钥是否 Web Checkbox，是否误填 API key |
| 域名错误 | Google 网站密钥的域名白名单、`RECAPTCHA_HOSTNAME` 与实际登录域名必须一致（见[登录域名与多域名](#登录域名与多域名)） |
| 组件成功但后端失败 | Enterprise API 是否启用；API key 与网站密钥是否同项目；API 限制是否包含 Enterprise API；IP 限制是否匹配服务器；额度及评分 |
| Google 网络加载失败 | 浏览器可访问 google.com/recaptcha；服务器可访问 recaptchaenterprise.googleapis.com；检查防火墙及地域网络 |

官方显式渲染的复选框不要求 action，评估请求不发送 expectedAction；没有 action 或返回空字符串不再被误判为失败。若返回非空操作名则仍拒绝非 LOGIN 的值。必须通过官方评估的 tokenProperties.valid、精确 hostname 与数值风险评分校验，不会因前端成功就放行。默认评分 0.5 在后台标记为使用默认值；清空自定义值时恢复默认。验证失败时显示凭据、域名、评分、接口配置、额度或网络等诊断类别。

[创建网站密钥](https://docs.cloud.google.com/recaptcha/docs/create-key-website) · [显式渲染复选框](https://docs.cloud.google.com/recaptcha/docs/instrument-web-pages-with-checkbox) · [创建评估](https://docs.cloud.google.com/recaptcha/docs/create-assessment-website) · [API key 管理](https://docs.cloud.google.com/docs/authentication/api-keys)

---

## 🧩 hCaptcha

1. 注册或登录 hCaptcha，按实际需求选择可用套餐。
2. 在 Sites 中新增站点，配置实际登录域名，复制 Sitekey。
3. 在 Settings 中获取或生成验证 Secret；重新生成可能影响其他正在使用旧 Secret 的应用，请先确认影响范围。
4. 打开 Sites → 对应站点 → Domain allowlisting。如果启用白名单，添加实际登录域名并保存，检查 Detected domains 中是否标记 Not allowed。不要误填 URL 或其他站点。
5. 在 Settings → Secret（或账户级 Secret 管理）复制与该站点所属账户对应的验证密钥，不能填入网站密钥字段。
6. 在独立测试实例保存字段，单独启用 hCaptcha，重新打开登录页并完成服务端验证后再配置正式实例。

| 控制台字段 | 项目配置 |
|:---|:---|
| Sitekey（UUID） | `HCAPTCHA_SITE_KEY` |
| Secret（秘密） | `HCAPTCHA_SECRET_KEY` |

使用真实站点密钥，不能使用官方固定测试密钥。域名白名单在供应商后台配置；本项目服务端发送预期 sitekey 并检查 Siteverify 成功结果。项目不校验 hCaptcha 返回的 hostname：官方说明该值来自浏览器、不可用于认证，且高负载时可能为 `not-provided`；主机名控制以供应商后台的域名白名单为准。

[官方开发指南](https://docs.hcaptcha.com/) · [域名白名单](https://docs.hcaptcha.com/domain-allowlisting) · [站点及 Secret 配置](https://docs.hcaptcha.com/switch)

---

## ☁️ 腾讯云验证码

1. 确认账号所属站点：[中国站](https://console.cloud.tencent.com/captcha) 或 [国际站](https://console.tencentcloud.com/captcha)。按所属站点开通产品、核实套餐，并在 Electerm 的「腾讯云账号所属站点」选择对应选项。国际站与中国站的 AppId 和 API 凭据不能混用。
2. 进入验证码控制台，创建面向 Web 的验证码应用，设置实际业务场景和域名白名单。
3. 在验证码列表复制 CaptchaAppId 和 AppSecretKey。
4. 打开 [访问管理 CAM 用户列表](https://console.cloud.tencent.com/cam/user)，新建专用子用户，授权仅验证码服务所需权限。腾讯官方票据校验指南推荐 QcloudCaptchaFullAccess 策略；有条件可进一步限制必要 API。不要使用主账号全权密钥。进入 [API 密钥管理](https://console.cloud.tencent.com/cam/capi) 创建该子用户的 SecretId、SecretKey，复制并安全保存。
5. 在项目中选择账号所属站点并填写全部四项，在独立测试实例单独启用，保存后，确认服务端登录验证通过。
6. 如需每次出现图形滑块，在同一个 CaptchaAppId 的验证管理 → 安全配置中选择始终验证/关闭智能免验证与无感验证，并选择滑块拼图。保存后等待平台配置生效。客户端类型必须为 Web/App、不能是小程序；确保不是国际站独立应用 ID 与中国站 SDK 混用。当前尚不支持 CaptchaAppId 强制加密鉴权（aidEncrypted），不要在该接入模式启用它。

| 控制台字段 | 项目配置 |
|:---|:---|
| 账号所属站点 | `TENCENT_REGION`（cn / intl） |
| CaptchaAppId（数字） | `TENCENT_APP_ID` |
| AppSecretKey（秘密） | `TENCENT_APP_SECRET` |
| API SecretId | `TENCENT_SECRET_ID` |
| API SecretKey（秘密） | `TENCENT_SECRET_KEY` |

验证码控制台只生成 CaptchaAppId 和 AppSecretKey 两项。SecretId 与 SecretKey 不是重复字段，而是调用官方云 API 的签名凭据，须在访问管理（CAM）中另外创建。项目界面将这两组凭据分开显示；建议使用专用最小权限子账号。

CaptchaAppId 不等于腾讯云账号 APPID。官方 SDK 可能依据平台设置返回正常票据而无需互动，项目无法从票据推断人是否实际拖动滑块。若明确要求每次交互，必须核实同一 AppId 的策略；项目仍拒绝容灾票据、错误回调和未通过服务端核查的票据。项目按 TENCENT_REGION 选择前后端官方接口。中国站使用 TJCaptcha.js 与 captcha.tencentcloudapi.com；国际站使用 https://ca.turing.captcha.qcloud.com/TJNCaptcha-global.js 与 captcha.intl.tencentcloudapi.com。两者均调用 DescribeCaptchaResult。保留始终验证与拦截策略托管；项目明确禁用自动勾选。切换所属站点保存后，重新启动独立测试即可，无需刷新配置控制台。UserIp 取可信 IP 来源验证过的客户端地址；未配置可信来源时取直接连接对端（反向代理后即代理地址），必须现场核实票据验证是否适用该网络拓扑。核验结果不含主机名，主机名控制以控制台的域名配置为准。

[快速入门](https://cloud.tencent.com/document/product/1110/36839) · [操作指南](https://cloud.tencent.com/document/product/1110/36831) · [服务端 API](https://cloud.tencent.com/document/api/1110/36926) · [票据核查及 CAM 授权](https://cloud.tencent.com/document/product/1110/75489) · [不弹出验证码的排查](https://cloud.tencent.com/document/faq/1110/36828)

---

## 🧠 极验 GT4

1. 按极验官方第四代产品入门指引提交账号申请；如需审核，等待供应商发送注册或开通指引。
2. 登录产品后台，进入业务管理，创建 Web 登录业务场景。
3. 选择第四代行为验证（GT4），配置适用策略及供应商要求的域名。
4. 进入业务场景的部署配置 / 部署检测，找到客户端和服务端部署信息。复制同一场景的验证 ID 与 KEY，不要使用其他场景的 KEY；按后台提示完成部署检测。
5. 在独立测试实例保存字段、单独启用极验并保存，完成服务端验证后再配置正式实例。

| 控制台字段 | 项目配置 |
|:---|:---|
| captcha_id | `GEETEST_ID` |
| captcha_key（秘密） | `GEETEST_KEY` |

不能混用第三代 GT3 密钥。当前服务端使用 GT4 二次校验接口，基于 captcha_key 生成 HMAC-SHA256 sign_token。校验结果不含主机名，主机名控制以业务场景的域名配置为准。

[官方入门](https://docs.geetest.com/gt4/overview/guide/beginner) · [第四代接入手册](https://docs.geetest.com/gt4/handbook/) · [服务端接入](https://docs.geetest.com/gt4/deploy/server)

---

## 登录域名与多域名

**建议每个部署只使用一个 HTTPS 登录域名**，并在宿主的 `PUBLIC_ORIGIN` 中设置它。这样验证码平台的域名授权、Cookie 与会话、来源校验、HTTPS 证书、反向代理和安全排查都只对应同一个名称。这是建议，不是限制：多个域名仍可使用（此时 `PUBLIC_ORIGIN` 须留空），扩展不会删除任何域名，也不会把访客跳转到其他域名。

使用多个域名时，**每个登录域名都必须在每个已启用的商业验证码平台获得授权**，并填入该平台对应的域名字段：

| 平台 | 域名字段 | 平台后台的授权规则 | 平台是否返回可信的主机名 |
|:---|:---|:---|:---|
| Turnstile | `TURNSTILE_HOSTNAME`（必填） | Hostname Management；填写的域名包含其子域名，不支持通配符 | 是，逐次核对 |
| reCAPTCHA | `RECAPTCHA_HOSTNAME`（必填） | 密钥的域名列表；填写的域名包含其子域名 | 是，逐次核对 |
| hCaptcha | `HCAPTCHA_HOSTNAME`（可选） | 站点的允许域名 | 否。官方说明该值来自浏览器，不得用于认证 |
| 腾讯云 | `TENCENT_HOSTNAME`（可选） | 应用的域名设置 | 否，校验结果不含主机名 |
| 极验 GT4 | `GEETEST_HOSTNAME`（可选） | 验证 ID 的域名设置 | 否，校验结果不含主机名 |

- 每个字段最多 16 个主机名，用逗号或空格分隔，例如 `login.example.com, ssh.example.com`；只填主机名，不含协议、端口、路径或通配符。即使平台按父域名授权，这里也要逐个列出实际登录域名。
- 可选字段留空时使用 `PUBLIC_ORIGIN` 的主机名；两者都没有时，扩展无法判断当前域名是否获得授权，照常显示验证码，由平台自己的域名限制决定，但**不提供备用验证码**。
- 控制台「验证码」页的“登录域名”列出浏览器地址栏中的当前域名、主登录域名、每个平台预期的域名，以及平台是否已在真实核验中确认过该域名。扩展无法读取平台后台的授权列表；Nginx 中出现的域名也不代表已获授权。当前域名取自浏览器，因为不少代理转发的 `Host` 与访问地址不同；它不说明代理的配置是否正确。

### 域名不匹配不是平台故障

当前域名不在某个已启用平台的列表中时，该域名上不签发任何验证，也不会减少所需的验证项。访客看到：“当前访问域名未获得该验证码平台授权，请通过正确的登录域名访问，或联系管理员。”

以下情况都**不会**计入平台故障，也**不会**触发备用字符验证码：域名不匹配或未授权、网站密钥或服务端密钥无效、接口配置错误、SDK 因域名限制报错、访客网络问题、答错、票据被拒或过期、反复失败或刷新、平台限流、本机过载，以及任何无法识别的错误。即使平台当时确实发生故障，未获授权（或无法确认）的域名也不能使用备用验证码。只有服务器自己的探测连续确认平台故障、管理员已开启备用验证、且当前域名在预期列表中，才会替换该平台对应的那一项（支持 Turnstile、reCAPTCHA 与 hCaptcha；腾讯云和极验从不替换）。

验证票据和回执绑定签发时的来源（协议、主机名、端口）与访客地址：在一个域名上完成的验证不能用于另一个域名。

### 从旧版本迁移

- 只使用一个域名，或已设置 `PUBLIC_ORIGIN`：无需任何操作。
- 使用多个域名：先在各平台后台授权每个登录域名，再把它们填入上表对应字段并保存。此前 Turnstile 与 reCAPTCHA 只接受一个主机名，其他域名一直无法通过核验；现在可以填写列表。
- 使用 hCaptcha 并开启了备用验证，但没有设置 `PUBLIC_ORIGIN`：v0.14.1 起需要填写 `HCAPTCHA_HOSTNAME`，否则 hCaptcha 故障时不再提供备用验证码。登录本身不受影响。
- 若填错域名导致所有登录域名都被拒绝：在宿主上停止服务，删除错误的 `*_HOSTNAME` 环境变量；若该值保存在控制台配置中，请使用恢复码或恢复停机备份（见[安装说明](install.zh-CN.md)）。保存后，若当前域名不在列表中，控制台会立即显示警告；请在退出登录之前改正。

### 真实平台测试的范围

项目的自动测试使用模拟的平台响应，覆盖上述分类规则，但不等于真实平台联调。平台后台的域名授权、SDK 在未授权域名上的实际报错以及账号资格，只能用您自己的密钥在实际域名上验证。

---

## 三种有效期

容易混淆的有三种计时，前两种属于厂商，第三种属于本服务器：

| | 含义 | 由谁决定 |
| --- | --- | --- |
| 挑战 | 组件等待访客操作的时间 | 厂商；组件会自行更新或提示 |
| 令牌 | 厂商接受该结果的时间：reCAPTCHA 与 hCaptcha 为 2 分钟，Turnstile 为 5 分钟 | 厂商；本服务器立即核验，且只核验一次 |
| 验证 | 已通过的结果在登录时有效的时间 | `CAPTCHA_VALIDITY_SECONDS`，默认 120 秒，所有平台一致 |

腾讯云的组件从不提示结果已过期，因此看起来比其他平台有效更久；现在登录页对所有平台显示本服务器的计时（见[验证码有效期与重试](install.zh-CN.md#验证码有效期与重试)）。

## 在扩展后台启用

1. 在宿主设置 `CAPTCHA_SETTINGS_DIR` 指向持久化私有目录，启用密码认证，登录后访问 `/captcha-settings/`。有 BASE_PATH 时加上对应前缀。
2. 在对应厂商的折叠面板填入字段。已保存的秘密字段不会返回浏览器，留空保持原值，可显式清除。
3. 点击「检查配置」只验证格式及必要字段，**不是实际厂商测试**。保存后点击「测试已保存的验证码」：商业验证平台会在同一域名的测试窗口中打开，控制台显示通过到哪个阶段（见[安全控制台](install.zh-CN.md#安全控制台)）。先在独立实例只启用一个厂商，保存后，使用实际 HTTPS 域名验证正常、错误、过期和重复提交的登录行为。
4. 正式启用前备份配置数据库与密钥，保留主机恢复权限。多选时必须全部验证通过。配置保存后立即生效。
5. 如使用环境变量，参照 [完整配置示例](../.env.example)。持久化设置优先于启动环境默认值。

商业验证码 SDK 在未认证登录文档中运行，需信任供应商脚本；不得把服务端密钥放到前端、Git 或截图中。验证失败不会自动放行。所有真实商业服务仍需现场联调，不保证供应商账号资格或免费额度。

## 排错与恢复

| 现象 | 核查事项 |
|:---|:---|
| 无法保存 | 必填字段、密钥格式、当前登录密码、会话和来源 |
| 组件不加载 | 浏览器网络、实际域名白名单、SDK 和 iframe 兼容 |
| 提示当前域名未获授权 | 平台后台与对应 `*_HOSTNAME` 字段是否都包含实际登录域名；这不是平台故障，不会出现备用验证码 |
| 组件通过但登录失败 | 服务端 API、凭据匹配、票据时效、评分、额度 |
| 保存后仍旧策略 | 刷新登录页，核对运行版本与保存版本 |
| 所有人都无法通过验证码 | 在宿主机运行 `electerm-captcha recover-captcha` 更换登录验证码，其他设置保持不变（[说明](install.zh-CN.md#没有可用的登录验证码)） |
| 需要临时停用某个平台 | 在宿主机运行 `electerm-captcha --disable-captcha 平台 --temporary 分钟数`，到期自动恢复（[说明](install.zh-CN.md#用命令启用停用与恢复登录验证码)） |
| 安全设置损坏 | 从[备份](install.zh-CN.md#备份与恢复)恢复 |
| Turnstile 提示服务端密钥无效 | Cloudflare 返回 HTTP 400 `invalid-input-secret`：请重新复制与该站点密钥配套的服务端密钥。这是配置问题，不是平台故障 |
| 极验提示没有提供验证 | 其脚本进入了离线模式：看似就绪并接受一切操作，本扩展会拒绝这种结果。请检查验证 ID、该 ID 的域名列表，以及访客能否访问 `gcaptcha4.gsensebot.com` 与 `gcaptcha4.geetest.com` |
| 腾讯云 1002 | 腾讯的说明是“调用 show 方法超时”（[错误码](https://cloud.tencent.com/document/product/1110/36841)），没有给出原因，不能据此认定网络或密钥有问题。本次尝试已结束：其结果不再被接受，其界面会被移除，五分钟内才加载出来的也是如此，之后不再保留该次尝试的任何内容；重试会获取新的验证。若反复出现，请换用其他浏览器或网络对比，并确认访客可以访问所选地域的腾讯服务器 |
| 腾讯云 1006 | 腾讯未能下发组件配置。官方列出的原因包括网络问题、账号欠费或应用停用，以及开启了 AppId 加密。可先重试一次；仍出现时请检查 CaptchaAppId、允许的域名、账户余额与加密设置 |
| 组件显示后没有反应或自带错误提示 | 显示不等于验证通过，只有平台对本服务器的答复才算。控制台能看到极验与腾讯的操作控件；Turnstile、hCaptcha 与 reCAPTCHA 只能看到其框架已在页面上，无法读取其中的内容，请直接查看组件本身的提示 |
| 验证组件没有出现 | 平台脚本已加载，但此后页面可见的 30 秒内没有出现可以操作的验证组件（与脚本自称是否就绪无关）。请重试，再检查浏览器扩展、网络与站点密钥允许的域名 |

完整恢复步骤见[中文安装说明](../README.md)。请勿在公网禁用认证或删除密钥来恢复。

腾讯国际站：[Web 接入](https://www.tencentcloud.com/zh/document/product/1159/49680) · [票据核查](https://www.tencentcloud.com/zh/document/api/1159/50367) · [JS 迁移指引](https://www.tencentcloud.com/zh/document/product/1159/73397)。
