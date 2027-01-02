# 架构说明

**简体中文** · [English](architecture.md)

Electerm Web CAPTCHA Plus 是官方 Electerm Web 的登录安全扩展，只使用宿主公开的扩展接口，不修改宿主认证代码。本文说明模块边界、主要流程、数据位置与特权模型。

## 组成

```text
浏览器                      Electerm Web 宿主（Node.js）              服务器
──────                      ────────────────────────────              ──────
登录表单 (form.js) ──────▶  登录钩子 ──▶ index.js ─▶ login/engine.js
  └ 其文件 (client/) ────▶ appExtend ──────────────▶ login/client-files.js
                                                   ├─ limits/*         （先准入，再执行任何工作）
                                                   ├─ captcha/*        ─▶ 厂商接口
                                                   └─ runtime/*        ─▶ 天爱 JAR（回环地址）
控制台 (settings/native.js) ▶ appExtend ─▶ settings/routes.js
                                                   ├─ settings/store.js ─▶ settings.sqlite + settings.key
                                                   └─ update-queue.js   ─▶ online-update/ ◀─ 更新服务（systemd）
                                                                                              └─ root 修复器（sudo，固定操作）
```

| 层级 | 路径 | 职责 |
|:---|:---|:---|
| 扩展入口 | `index.js` | 实现宿主的 `login`（`challenge`、`beforePassword`、`verify`、`clientFile`）、`settings` 与 `appExtend` 接口；持有当前策略，保存后原子替换。`runtime/graceful-stop.js` 在收到停止信号且工作完成后结束宿主进程，因为当前宿主会捕获该信号却不退出。它读取宿主自己的运行组件列表（`src/app/widgets/load-widget.js` 的 `listWidgetInstances`），这是宿主的内部模块；宿主没有它时，停止记录会说明无法得知组件状态。 |
| 宿主兼容 | `host-compat.js`、`scripts/manager/host_compat.py` | 扩展在扩展接口之外依赖 Electerm Web 的内容：管理接口绑定的会话 Cookie，以及识别兼容宿主的文件。`test/host-compat.test.js` 在每个固定宿主版本上逐项核对。 |
| 登录引擎 | `login/` | `engine.js` 组合 `captcha.js`（一次性验证码挑战与回执，每项有自己的状态与期限，按客户端的签发限流）与 `second-factor.js`（邮箱 OTP、带防重放的 TOTP、恢复码）；`validity.js` 是验证有效期的唯一规则；`legacy-captcha.js` 生成本地字符与滑块验证码，`smtp.js` 负责发信，`mail-text.js` 保存邮件文字。状态只保存在进程内存。`client-files.js` 提供登录页的构建文件。 |
| 限流 | `limits/` | 每个进程一个保护引擎（`engine.js`，由 `index.js` 创建），所有受保护路径共用：验证码签发、刷新与校验、登录、二次验证、恢复码、邮件与健康探测。`catalog.js` 列出每项限制的默认值、范围以及关闭限流后仍生效的强制上限；`window.js` 为有界滑动窗口，`gate.js` 为并发控制与有界先进先出队列，`identity.js` 生成客户端、IPv6 前缀与会话标识，`policy.js` 负责校验，`outcomes.js` 生成 429 与 503 响应，`stats.js` 为聚合计数，`status-file.js` 写入 `electerm-captcha limits` 读取的状态文件。见 [rate-limiting.zh-CN.md](rate-limiting.zh-CN.md)。 |
| 验证码适配 | `captcha/` | 每种验证码一个适配器（`image`、`altcha`、`tianai`、`tencent`、`geetest`、`turnstile`、`hcaptcha`、`recaptcha`），全部由服务端核验。`health.js` 与 `health-probes.js` 监测其可用性，`errors.js` 区分供应商不可用与答案被拒绝，`vendor-http.js` 是商业校验接口唯一的 HTTP 客户端（见下文）。 |
| 设置服务 | `settings/routes.js`、`settings/routes/`、`schema.js`、`validation.js`、`field-status.js`、`managed-settings.js`、`store.js`、`login-guard.js`、`ip-whitelist.js`、`updates.js`、`update-queue.js`、`console-session.js`、`policy-changes.js` | `/captcha-settings` 下需认证的管理接口（每组路由一个模块，共用 `routes/context.js`，见[控制台授权](#控制台授权)）、配置模式与校验、控制台可获知的字段状态、加密配置存储、登录防护（IP 封禁、全局暂停）、可信 IP 来源与白名单、版本检查及更新请求队列。 |
| 控制台界面 | `settings/native-security.jsx`、`settings/console/`、`settings/*.jsx`、`settings/*.css` | `host-job.js` 跨越重启跟踪更新与修复任务，`repair-result.jsx` 只在登录后的控制台内显示修复结果及其当前是否仍然有效；`console/sections/limit-status.jsx` 与 `electerm-captcha limits` 使用相同数据；`runtime-text.js`、`audit-text.js`、`test-advice.js` 是各状态、审计事件与测试阶段的文字说明。React 与 Ant Design 安全控制台，由 esbuild 构建为 `settings/native.js`。`native-security.jsx` 持有草稿与全部接口请求（`console/client.js`），位于 `console/gate.jsx` 的密码步骤之后；各栏目（`console/sections/`）通过 `ConsoleContext` 渲染，`console/save-rules.js` 判断草稿能否保存。本地验证码在页面内测试（`native-test.jsx`），商业验证码在独立窗口中测试（`test-window.jsx`）。 |
| 登录界面 | `form.jsx`、`ui/`、`scripts/build.js` | 登录表单组件。`ui/widget-painted.js` 判断厂商组件是否真正显示，`ui/console-return.js` 在从控制台发起的登录之后返回控制台。`form.js` 只是一个加载器（`ui/entry.js`），由宿主通过 `clientFile` 提供；它在从 `client/` 加载表单的同时请求挑战。`ui/captcha-controller.js` 保存每一部分的状态，`ui/sdk-loader.js` 是厂商 SDK 唯一的加载器，`ui/request.js` 是唯一发送请求的位置（见[登录页的文件与请求](#登录页的文件与请求)）。 |
| 天爱运行 | `runtime/`、`services/tianai/`、`assets/tianai/` | 在回环地址、随机端口上以独立令牌启动经过校验的内置 JAR，空闲时退出；SDK 构建为沙箱框架使用的一个自包含文档。 |
| 安装器 | `bootstrap.sh`、`scripts/quick_install.py`、`scripts/install.py`、`scripts/manager/`、`scripts/manage-host.js` | `manager/progress.py` 负责终端阶段提示与操作日志，`inventory.py` 是菜单与所有命令共用的部署列表，`overview.py` 给出区分各部署的信息，`login_captcha.py` 与 `captcha_status.py`（配合 `scripts/login-captcha.js`）负责宿主机上的登录验证码操作，`nginx_sites.py` 在不使用 sudo 的情况下判断 Nginx 状态与部署域名，`removal.py` 处理完全卸载及其保留内容。源码宿主与官方 Docker Compose 部署的一键安装、升级、查询与卸载，带暂存、备份与回滚。`install.py` 是命令行入口，每个操作都按同一顺序执行：只读检测（`manager/preflight.py` 以及 `provision_updater` 与 `proxy_repair/terminal_setup` 的 `assess` 函数）、一份执行计划与一次确认（`manager/consent.py`）、执行，最后给出一份结果（`manager/report.py`），内容来自事后重新检查（`manager/results.py`）：成功、部分成功或失败；只有重新确认版本、注册与行为都恢复后，才把回滚记为已核实。`host_actions.py` 包含安装、升级、卸载之外的操作（授权、重启、备份、恢复、清理、新建 Docker 部署）。`manager/signature.py` 在执行下载版本的任何内容之前校验其发布签名，供 `bootstrap.sh`、管理命令与更新服务使用。执行已计划操作的代码以将要操作的事实调用 `consent.approved()`：不在已确认计划中的操作不会执行，事实与计划不符则停止运行。`quick_install.py` 负责识别部署、询问组件并交给 `install.py`。`manager/target.py` 描述一个部署，`components.py` 负责一次输入的组件选择与天爱运行时的状态（先判断部署位置是否支持，再判断文件），`tianai_runtime.py` 只安装或修复该运行时，`access.py` 负责各部署方式的两项宿主授权，`status.py` 提供菜单状态，`health.py` 是全面检查，`logs.py` 与 `redaction.py` 负责日志，`backups.py` 与 `restore.py` 负责本地备份，`removal.py` 负责完全卸载，`messages.py` 是所有固定消息的中文。`manager/` 还包含供置备、更新代理与代理修复共用的宿主管理模块（`common`、`host_env`、`host_compat`、`deploy`、`systemd`、`source_install`、`docker_install`）。 |
| 宿主任务 | `scripts/update-agent.py`、`scripts/provision_updater.py`、`scripts/job_errors.py` | 可选的更新服务（以部署用户运行的 systemd 服务）处理控制台发起的在线更新与反向代理修复。 |
| 反向代理修复 | `scripts/proxy_repair/`、`scripts/proxy-root.py`、`scripts/proxy_config.py`、`scripts/proxy_web.py` | `near_misses` 列出已转发到本服务但无法修复的站点及原因，`verification` 判断上次修复的证明当前是否仍然成立。识别宿主前的 Nginx 站点，授权并调用 root 修复器，修改宿主 `.env`。`proxy_repair/` 是部署用户一侧：`root_helper`（已安装修复器的文件、摘要与调用）、`repair_plan`、`nginx_route`（HTTPS 站点与运行中的 Nginx master）、`site_files`（核对每个已加载文件的归属；宝塔/aaPanel 的站点目录等只有 root 可以查看的位置，通过管理员的 sudo 核对）、`sudo_rule`、`terminal_setup`（评估并执行授权、修复与迁移）、`web_job`（源码部署的修复任务、日志、恢复与撤销）、`docker_job`（Docker 部署的同类任务）、`undo`（修复失败后核对并决定如何报告）与 `env_file`。`proxy-root.py` 与 `proxy_config.py` 是 root 修复器本身；两侧以同一方式识别 Nginx master（`proxy_config.select_master`：服务的主进程，没有主进程的服务则取其控制组中唯一的 root master；宝塔/aaPanel 面板在服务之外重启 Nginx 时，由 `proxy_config.panel_master` 依据程序文件身份、命名空间、编译时配置与属主识别该 master）。`proxy_web.py` 只保留 v0.7.5 及更早版本的更新代理在线更新后会导入的名称。 |
| 工具 | `tools/`、`.github/` | 代码检查工具（`tools/lint/`）与仅测试使用的依赖（`tools/test/`）各有独立锁文件，不进入主机安装。版本一致性、许可证与必需检查校验，CI、CodeQL、发布流程及一次性集成测试环境。历史 Electerm Web Plus 同步工具已在 v0.13.0 删除，仅保留在 Git 历史中。 |

## 登录流程

1. 登录表单向 `challenge` 请求已配置的各验证码部分。每部分在服务端生成，并绑定浏览器 Cookie 与 TCP 对端；服务端接受的部分在有效期内有效（`login/validity.js`），之后单独失效：依赖它的回执被撤回，其他部分保留，该部分重新验证后签发新回执。回执只能使用一次。
2. `beforePassword` 先执行登录防护（临时 IP 封禁、全局暂停；IPv6 访问者与限流一样按 `RL_IPV6_PREFIX` 网段计算）与登录限流（按客户端、全局、并发及按账号退避；被拒绝时返回 429 与 `Retry-After`），再要求每个已配置部分都有有效且未使用的回执，之后宿主才校验密码。如有部分在此前过期，响应会指明是哪一项（`captcha-expired`），页面只重做该项并保留密码。在这一步被拒绝的请求计入该地址的封禁，但不计入全局暂停；白名单地址不受全局暂停影响（见 docs/install.zh-CN.md 的“登录保护”）。宿主自带的退避按 TCP 对端统计所有拒绝。对地址已验证的访问者，改由 `login/visitor-budget.js` 按访问者执行该计数（`limits/visitor-backoff.js`，数值与宿主相同）：它自行应答失败并让钩子抛出异常，而宿主不统计异常。宿主的约定没有写明这一点，因此只在 `browser-auth.js` 的摘要列于 `host-compat.js` 时启用，否则仍由宿主照常统计。
3. 密码正确后执行 `verify`。启用邮箱 OTP 或 TOTP 时开始第二步，只有第二步通过宿主才签发会话。白名单地址跳过验证码与二次验证，但不跳过密码。
4. 保存配置时先完整准备新策略再原子替换；旧策略下未完成的挑战、回执及第二步全部失效。`login/sessions.js` 记录每个会话如何获得（由白名单豁免，或提供过哪些二次验证，仅保存指纹），并在修改提交后让不符合新策略的会话在宿主处退出登录：`host-compat.js` 的 `hostSignOut` 通过回环地址以该会话请求宿主自己的 `/api/logout`，再确认宿主已拒绝该会话。发起修改的会话在收到响应后最后处理。未能结束的会话由控制台拒绝并重试。
5. 由其他途径保存的设置（宿主终端、另一个进程）会在下一次登录前、且在十秒内生效（`settings/follow-store.js`）。`runtime/instances.js` 发现同一设置目录上的第二个运行中进程；设置 `PLUS_SINGLE_ACTIVE=1` 时只让其中一个开始监听（docs/install.zh-CN.md 的“一个站点，一个进程”）。

## 登录页的文件与请求

宿主每次访问都以不压缩、不缓存的方式提供 `form.js`，因此它只是一个约 1 KB 的加载器。其余内容由 `scripts/build.js` 放入 `client/`，文件名包含内容哈希；`login/client-files.js` 在启动时一次性读取这份固定列表，在 `/api/login/client/` 下以压缩、可长期缓存的方式提供。升级会改变文件名，新旧文件不会混用。缺少构建产物时扩展拒绝启动，而不是提供没有表单的页面。挑战、答案、令牌与配置始终以 `no-store` 响应，从不经过这条路径。

1. 加载器同时发送首个 `challenge` 请求、向该挑战列出的厂商建立连接，并导入表单。
2. 得知挑战内容后，表单立即开始加载所需部分：厂商 SDK（各自从厂商加载原版，每个页面一次）、ALTCHA 代码、天爱框架。挑战中没有的供应商不会加载任何内容，也不会联系其域名。
3. 各部分相互独立。浏览器最多同时核验两项，每次只请求一个新挑战；服务端对每一部分只允许一个进行中的请求（`entry.busy`），并为响应编号（`sequence`），响应乱序到达时页面保留最新状态。`ui/captcha-controller.js` 是每一部分的状态机（uninitialized、loading、initializing、ready、verifying、verified、expired、failed、unavailable），已被替换的组件发出的事件会被忽略。响应慢或正在启动的供应商不会拖住其他部分，回执仍要求全部部分通过。
4. 每个请求都有时限，未经访客操作不会重复发送；只有厂商脚本获取失败时会再请求一次。

天爱 SDK 运行在不透明源的沙箱框架中，浏览器不会缓存这类框架的子资源。因此其文档直接包含 SDK，由文档自身缓存。其内容安全策略以哈希指定两段脚本，不允许任何网络访问。

`captcha/vendor-http.js` 将到校验接口的连接保持 45 秒，并在签发含商业验证码的挑战时预先建立一条连接，校验因此不必从 DNS、TCP 与 TLS 开始。共享的只有连接：每个令牌在自己的请求中发送，结果只使用一次。只有请求从未离开本机，或厂商提供幂等键（Turnstile）时，才重试一次。重定向、过大的响应、超时与网络错误从不视为成功。设置 `NODE_USE_ENV_PROXY` 或 `--use-env-proxy` 时，请求与 v0.14.0 之前一样经 Node 自带的 `fetch` 发送。

测量结果见 [performance.zh-CN.md](performance.zh-CN.md)。

## 控制台授权

`settings/routes/context.js` 构造三条检查链，每个路由使用其中一条：

1. `protect`：宿主自己的 `requireSession`（会话 Cookie、有效期，以及读取之外请求的来源），再核对管理员身份。不采信请求对自身的任何声明。页面、资源与密码步骤只使用这一条。
2. `manage`：另需当前会话的控制台授权，除非生效策略为 `ENABLE_CONSOLE_PASSWORD=0`。全部数据与操作都使用它。`change` 再要求 JSON 内容类型，跨站表单无法发送。
3. `elevated`：无论设置如何，另需在当前会话中验证过密码。显示已保存的密钥与启动宿主任务使用它。

`settings/console-session.js` 在内存中保存授权，以会话 Cookie 与身份的哈希为键：它不会比会话更久，不能转移到其他会话，重启后失效，浏览器中也没有任何东西代表它。保存开启该设置的策略会清除全部授权。

商业验证码测试是没有 opener 的顶层窗口。其内容安全策略只允许请求本服务器的 `api/test/` 与厂商，禁止嵌入本来源的框架、弹出窗口和顶层跳转；其背后的引擎（`settings/routes/tests.js`）使用独立的挑战，测试回执不是登录回执。

## 可用性与备用验证

`captcha/health.js` 为每个已启用的验证码服务和每个备用渲染器（`renderer:native`、`renderer:js`）维护一个状态：UNKNOWN、HEALTHY、REACHABLE、SLEEPING、STARTING、DEGRADED、UNAVAILABLE、RECOVERING、CONFIG_ERROR。

- 只有监测自身的探测会改变状态。探测按定时器运行（同时最多两个，各有超时）；登录请求只能请求提前探测（`signal`，同一服务至少间隔 10 秒）。答错、被拒绝的令牌、刷新和请求字段都不会到达监测。
- 探测结果为 ok、reachable、sleeping、starting、unavailable、config、rate-limited、restricted 或 inconclusive。本进程过载（事件循环 p99 超过 250 毫秒、负载超过 CPU 数的三倍、签发接近全局预算）时的 unavailable 记为 inconclusive。
- 连续 `failures` 次确定的失败后先进行有限的恢复（重启天爱，每个 `cooldown` 周期最多 `attempts` 次），仍失败才进入 UNAVAILABLE。故障一经确认，在 RECOVERING 期间保持确认，直到连续 `successes` 次正常（防止反复切换）。rate-limited 与 inconclusive 既不开始也不结束故障。商业验证码在最后一次失败的探测之后最多替换 30 分钟（`evidenceMs`），与检测间隔无关，每次签发时都由 `failoverActive` 判断；本机服务的判断保留三个检测间隔（若更长）。
- 商业验证码只在对其授权备用验证时探测，并受 `probeBudget` 限制：额度每 5 分钟恢复一次（reCAPTCHA 为 10 分钟），最多累积 8（6）次。这是平均值；无论由谁请求，两次之间的最短间隔为 1 分钟；收到 HTTP 429 后等待时间逐次翻倍，最长 1 小时。
- 腾讯云与极验：`captcha/reachability.js` 不携带密钥、ID 或凭证访问公开的核验接口。得到符合文档格式的响应记为 REACHABLE，从不记为 HEALTHY；只有连续三次无响应或 HTTP 5xx 才算故障，且只有 `CAPTCHA_FAILOVER_REACHABILITY` 才允许替换。
- 状态属于得出它时的设置（`providerFingerprint`）：更换密钥后从 UNKNOWN 开始，更换前发出的探测结果会被丢弃。
- `captcha/outcomes.js` 以固定类别统计真实核验的结果，自身不产生请求；`captcha/diagnosis.js` 据此给出五项独立事实与一条建议，供控制台以及（通过状态文件）终端使用（`scripts/manager/captcha_diagnosis.py`）。

`login/captcha.js` 在签发挑战时按验证项决定是否切换，依据 `health.failoverActive(provider)`（已监测、已授权、已确认）；商业验证码还要求 `captcha/hostnames.js` 确认当前登录域名属于该平台的预期域名。域名不在预期列表中时完全不签发，且这两种情况都不会到达监测。被替换的验证项保留自己的键，并从第一个正常的渲染器（先原生、再纯 JavaScript）获得独立的字符挑战（答案、编号、有效期）；没有可用渲染器则拒绝签发（fail closed）。服务器记录每个键由哪种方式承担（`entry.effective`），核验只依据该记录。核验时服务无法应答返回 503 `captcha-unavailable`，从不算作答错。

## 内置天爱运行时

`runtime/managed-tianai.js` 是一个小状态机：sleeping、starting、running、stopping、error、restricted、disabled。每次启动前（以及每次健康检测时）它会通过 `runtime/environment.js` 判定部署所在位置，最多每分钟一次：只有 `supported` 位置允许天爱启动；宝塔受管目录（`protected_environment`）或无法确认的位置（`unknown`）会停止天爱，并将其报告为 RESTRICTED，不计失败、不做恢复尝试（见[支持范围](compatibility.zh-CN.md)）。Docker 容器读取由安装器与宿主代理为其容器 ID 写入的 `host/environment.json`（`scripts/manager/environment.py` 与 `docker_host.write_environment`）；源码部署自行判定其目录。除非设置 `TIANAI_ALLOW_SYSTEM_JAVA=1`，只运行内置 Java；启动前按 `.runtime/jre.manifest.json` 检查，运行时不修改任何文件权限。`ensure()` 让所有调用者共享同一次启动；启动有预算（10 分钟内 5 次），失败后退避 3 秒，只有在进程报告端口、通过 `/health` 并为每个已配置类型生成一次挑战之后才算就绪，整体上限 45 秒。Java 路径只查找一次（`java -version` 超时 20 秒），JAR 校验异步进行。开启空闲休眠时，进程在空闲时间后停止，但调用进行中、或其发出的挑战仍可能被核验时（Java 保留 120 秒）不会停止。关闭休眠时，意外退出会以逐步加长的间隔重启。宿主从不等待 Java：两者同时启动；打开含天爱的登录页会唤醒休眠的服务（`login/captcha.js`），访客点击时通常已经就绪。需要等待启动的请求在等待期间不占用限流并发许可。进程退出后的挑战报告为 `state-lost`（不可用），而不是答错。`probe()` 从不唤醒服务。

## 管理命令

`scripts/manage_cli.py` 是持久的 `electerm-captcha` 命令，启动器与部署记录由 `manager/command.py` 管理。它复用菜单（`tui.py`）与 `install.py`；从已安装副本运行时，安装与升级通过 `manager/release.py` 下载的精确正式版本执行。只读命令不做任何更改，变更沿用安装器的计划与一次确认。`electerm-captcha limits` 读取保护引擎写入的状态文件（设置目录中的 `limits-status.json`，权限 0600，不含客户端地址）。

命令或菜单针对哪个部署，由 `manager/inventory.py` 一次确定：安装记录与检测结果合并为一份列表，每个 Compose 服务、独立容器或 systemd 服务各占一项，顺序只取决于部署本身。编号立即解析，此后使用该项自身的路径与服务。每份计划保存所针对部署的特征（`overview.fingerprint`），确认之后由 `consent.accept` 再次核对。

### 宿主机上的登录验证码操作

`recover-captcha`、`--enable-captcha`、`--disable-captcha` 与 `--restore-captcha` 都通过一次安装器运行（`manager/login_captcha.py`）和扩展自带的 `scripts/login-captcha.js` 完成。请求的含义以及是否允许，只在 `settings/host-captcha.js` 一处判断，计划与写入使用同一段代码：第一次调用只回答将要做什么，第二次调用仅在设置修订号与结果都相同时执行。调用方从不提供验证码列表，因此保留的平台不算新增，也无需单独许可；任何请求都不能关闭全部验证码。

更改记录与策略在设置数据库的同一事务中写入（`captcha_changes`，`settings/store.js`）。临时更改由服务自己结束（`settings/captcha-change.js`）：启动读取设置时、定时器到期时，以及定时器延迟时的下一次登录请求之前。结束更改会产生一个新的修订号，且只修改 `CAPTCHA_TYPE`。无法写入时，服务仍在内存中执行原来的策略，并每分钟重试保存。其他任何对 `CAPTCHA_TYPE` 的写入都会使该更改失效。进程实际执行的策略写入 `limits-status.json`，供宿主机与已保存的设置比较。

菜单只显示状态，并为每个操作启动一次 `install.py`；其中没有安装逻辑、安全策略或第二次确认。状态（`manager/status.py`）来自文件、systemd、Docker 与本机监听端口：不访问 GitHub，不启动天爱，也不写入任何内容。安装器通过私有文件把结果交给菜单，因此从不只凭退出状态判断操作结果。

## 数据

| 数据 | 位置 | 保护方式 |
|:---|:---|:---|
| 策略、加密凭据、审计日志、恢复码摘要、已用 TOTP 步长 | 配置目录（默认 `DB_PATH/captcha-plus`）中的 `settings.sqlite` | 目录权限 0700；密钥字段以 `settings.key` 进行 AES-256-GCM 加密；常规接口不返回。登录审计记录在每个事件循环轮次中以一个事务写入 |
| 挑战、回执、限流计数 | 进程内存，有上限（8192 个客户端、4096 个会话） | 自动过期，重启即清空（见 docs/rate-limiting.zh-CN.md） |
| 限流状态（`limits-status.json`） | 设置目录 | 0600；只含计数与限制，不含任何地址 |
| 服务端失败日志（`failure-log.js`） | 宿主进程的标准错误输出（systemd 日志或容器日志） | 每行只含模块、固定代码以及错误类型和系统代码（如 `EACCES`、`ECONNREFUSED`），不含错误消息或任何值；一分钟内的重复只计数、不逐条输出 |
| 更新与修复请求及状态 | 配置目录中的 `online-update/` | 与更新服务交换的私有文件；更新服务不执行其中的任何路径或命令 |
| 备份 | Compose 文件旁的 `backups/saved/`，源码部署为 `~/.local/state/electerm-captcha-plus/backups/` | 目录 0700、文件 0600；清单记录每个文件的摘要与部署身份；使用前核对数据库与密钥是否匹配 |
| 修复计划 | 经管理员同意一次性写入的 root 所有计划文件 | 只由 root 修复器读取 |

## 配置字段

每个受管字段只在 `settings/schema.js` 中声明一次：默认值、数值范围、是否为密钥以及所属分组或厂商。存储、接口、凭据状态与查看规则以及控制台的字段标签都从这里派生字段列表；服务端校验规则位于 `settings/validation.js`。字段值按优先级依次来自：控制台保存的值、宿主环境变量、模式中的默认值。仅宿主字段（如 `SERVER_PASS`、`TIANAI_URL`、`TIANAI_TOKEN`）不能在浏览器中编辑，密钥字段不会出现在常规响应中。新增字段时在模式中声明，需要时补充校验规则，并写入 `.env.example`；`.env.example` 或控制台标签与模式不一致时 `test/schema.test.js` 会失败。

## 特权模型

网页进程以部署用户运行，永远不获得通用 sudo 权限。

- **更新服务**：仅在安装器征得同意后安装，作为同一用户的 systemd 服务。只接受私有队列中的固定请求类型，只下载本仓库的正式版本标签，用已安装版本中的密钥校验其签名（`manager/signature.py`），再运行该版本中的安装器。源码宿主的停启只通过精确授权这两条 `systemctl` 命令的 sudoers 规则完成。在线更新与网页修复分别授权：服务单元的参数写明可以执行哪一项（另一项即使被请求也会拒绝），网页修复还需要修复器自己的 sudoers 规则，最后一项撤销时共用的服务权限一并移除。
- **root 修复器**：`proxy-root.py` 与 `proxy_config.py` 经管理员在终端明确同意后安装为 root 所有文件，只在终端安装或升级的同一份计划中更新，网页更新永远不会替换它们。只接受针对固定 root 所有计划的 `check`、`status`、`inspect`、`apply`、`rollback` 与 `commit`；`revoke` 需要管理员本人的 sudo。Nginx 以 root 解析任何配置前，修复器先校验整个 include 树；每次变更都有事务日志、备份与回滚。`apply` 失败时修复器会自行撤销，撤销本身也可能失败，所以每次尝试 `apply` 之后修复任务都会再次询问修复器（`inspect`），并重新读取信任设置与服务状态（`proxy_repair/undo.py`）：全部与修复前一致才报告已回滚；否则保留双方的事务日志，由下一次运行在持有操作锁时补做，且不覆盖他人此后的改动。
- **Docker 宿主代理**：在以 root 管理的 Docker 主机上，同一更新服务以 root 运行（`docker_agent.py`，由 `update-agent.py --docker-home` 启动），只服务一个已注册的 Compose 服务。它始终守护注册（见下文“持久化”）。其他能力（`agent/capabilities.json`：在线更新，以及限时、仅可使用一次的后台修复授权）在终端分别授予和撤销；终端修复不需要也不消耗后台授权。容器唯一可写的宿主路径是请求目录（`queue/`，挂载在设置目录的 `online-update/` 上）；宿主代理从 root 所有的上级目录打开它一次，并通过不跟随链接的 `O_PATH` 描述符读取其中条目。更新只以 `--pull never` 重建该服务；修复复用 root 修复器，把代理信任写入 `host/proxy-trust.env`（root 所有，只读挂载），重启容器并端到端验证 HTTPS 链路。
- **协议版本**：两个修复器文件中的 `PROTOCOL` 标识接口版本。兼容改动保持不变；安全修复或接口变化会递增，每台主机需要在终端重新授权一次。每个已发布修复器的摘要记录在 `RELEASED_HELPERS` 中，由 `tools/check-release.py` 校验。
- **已有的宽泛 sudo**：部署用户本已可免密码以 root 运行任意命令时，安装器在计划中说明有限授权不会增加隔离，并且从不修改该用户的 sudoers 规则（见 docs/install.zh-CN.md 的“部署用户的权限”）。

## 持久化

CAPTCHA Plus 默认保持注册：宿主自身的更新、重新构建、容器重建与重启都不会让登录只受密码保护；注册无法保持时，宿主根本不提供登录。

| | 注册位置 | 由谁保持 | 何时失败关闭 |
|:---|:---|:---|:---|
| 源码 | 宿主的 `config.js`（上游 git 不跟踪） | `git pull`、`npm ci`、重新构建；systemd drop-in `50-captcha-plus.conf` 在每次启动前恢复缺失的 `config.js`（`manage-host.js ensure`） | 宿主登录不再调用扩展或 `config.js` 被替换（不启动）；启动后 CAPTCHA Plus 不响应（`manage-host.js verify` 使本次启动失败） |
| Docker | 部署自身 Compose 文件中、标记注释之间的四个绑定挂载（`scripts/manager/compose_registration.py`） | 按该文件的每次重建（面板重建与更新镜像、`docker compose up`）及重启；root 主机上宿主代理的守护会补回这些行，并重建缺少挂载的容器 | 镜像不会调用扩展（不启动）；root 主机上，CAPTCHA Plus 不响应的容器会被守护停止 |
| `docker run` 容器 | 相同的挂载，通过按容器自身的 `docker inspect` 定义重建来加入（`scripts/manager/standalone.py`）；一份仅 root 可读的记录代替 Compose 文件 | 重启与主机重启；宿主代理的守护会为手动重新 `docker run` 的容器补上挂载，并保留其新定义 | 与 Compose 相同 |

两种生成的 `config.js` 都先运行 `host-guard.js`：它在宿主自己的文件中检查宿主加载登录扩展、在密码前及验证时调用扩展的代码路径（文件列表在 `host-compat.js`；`test/host-compat.test.js` 对每个固定宿主运行该检查），缺少任何一处就在加载任何内容前抛出错误。宿主把抛错的 `config.js` 视为启动失败。Docker 的 `config.js` 还会加载 `host-state.js`，读取宿主状态目录（部署信息与代理信任；Compose 文件中设置的值优先）。Compose 修改是经 `docker compose config` 校验的文本插入（服务配置除这几个挂载外必须完全一致），原文件先备份，卸载时若文件未被改动则原样恢复。

## 兼容性

| 范围 | 已测试 |
|:---|:---|
| Electerm Web 宿主 | 6.3.6（`0ea3040`，最早支持版本）、`f9bca38`（原生设置菜单，上游 PR #43）、6.6.6（`5785b2c`）与 6.8.9（`006a58b`）；官方 Docker 镜像 6.3.6 与 6.8.6（[版本与摘要](compatibility.zh-CN.md#已测试的-electerm-web-版本)） |
| 运行环境 | Node.js 24；内置天爱服务需要 Java 21 |
| 架构 | amd64 与 arm64（GitHub 托管运行器） |
| 权限与反向代理 | Debian 12 + sudo.ws；Ubuntu 26.04 + sudo-rs 0.2.13；宝塔/aaPanel 目录布局 + Nginx 1.26 |
| CI 未覆盖 | 宝塔/aaPanel 面板程序本身（v0.15.1 曾[手动运行](compatibility.zh-CN.md#部署方式与反向代理)）、真实商业验证码账号、真实部署环境 |

定时工作流（`upstream.yml`）每周针对上游 Electerm Web 最新提交运行单元测试。它只用于提前发现上游变化，不是发布门禁。

## 测试

每个版本都须通过两个阶段：开发机上的本地测试，以及 GitHub Actions 的全部必需检查（`tools/ci/required-checks.txt`）。覆盖两个支持宿主上的单元与回归测试、模拟系统调用的安装器测试、使用模拟厂商 SDK 的真实 Chromium、真实天爱 Java 服务，以及一次性容器中的真实 systemd、sudo、Nginx 与 Docker 场景。其中 `login-limiter` 记录官方宿主自带登录退避在 Nginx 之后的行为，并检查代理修复后每个访问者只为自己的失败等待；`workers` 检查一个站点的两个进程，`mixed-deployments` 检查同一台机器上的源码与 Docker 部署互不影响。`test/limits.test.js` 覆盖限流引擎（测试 D44–D52，包括 1000 个同时出现的身份）。发布门禁见 [AGENTS.md](../AGENTS.md)。
