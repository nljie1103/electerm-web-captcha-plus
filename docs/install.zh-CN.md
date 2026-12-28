# 安装管理器

适用于已构建、支持登录扩展接口的 Electerm Web（Node.js 24+，Linux/macOS）。Docker 模式使用官方镜像内的 Node.js，不要求宿主另装 Node.js。需要 Bash、Python 3、Git、tar；Docker 模式需要 Docker Engine、Compose v2 或兼容的新版本以及当前用户的 Docker 权限。安装器不以 root 运行构建或安装、不自动安装系统组件；管理 systemd 服务时仅对停启命令申请 sudo 授权。

## 一键安装

先备份现有宿主数据与密钥，确认信任 [bootstrap.sh](../bootstrap.sh)。在有交互终端且已安装 curl、Git、Python 3、Bash、tar 的服务器上执行：

```bash
curl -fsSL https://raw.githubusercontent.com/nljie1103/electerm-web-captcha-plus/v0.16.0/bootstrap.sh | bash
```

执行后进入管理菜单。菜单先只读检测部署（唯一部署直接选中；多个部署时选择；没有检测到时手动输入路径或新建 Docker 部署），再显示系统、部署、版本、服务与扩展状态、天爱运行时、两项授权、真实访客 IP 和关联域名。打开菜单不访问 GitHub，不唤醒天爱，不重启服务，也不修改任何内容。

| 菜单 | 内容 |
| --- | --- |
| 1 安装 / 升级 | 未安装时为“安装 CAPTCHA Plus”：[选择组件](#选择组件)后安装。已安装时为“升级 CAPTCHA Plus”：直接升级到最新正式版本，不再询问组件 |
| 2 组件管理 | 天爱运行时（安装或修复、卸载）、在线更新（启用或修复授权、停用并撤销）、[Nginx 反向代理管理](#反向代理-ip-一键修复)（检测与验证、授权网页一键修复、立即修复、撤销网页修复授权、恢复原始代理配置） |
| 3 服务维护与诊断 | 全面健康与安全检查、重启服务、限流与资源保护状态、六类日志 |
| 4 备份与恢复 | 创建、查看与恢复本地备份，回滚到指定正式版本，保留数量，清理，见[备份与恢复](#备份与恢复) |
| 5 卸载 | 标准卸载（保留扩展数据）、完全卸载（删除扩展数据），见[卸载](#卸载) |
| 6 语言设置 | 简体中文、English |

所有子菜单用 `0` 返回，主菜单用 `0` 退出。菜单一次只显示一种语言（首次选择后保存；也可用 `--lang zh` 或 `--lang en`），设置 `NO_COLOR` 或加 `--no-color` 时不使用颜色，每次操作的日志脱敏保存在 `~/.local/state/electerm-captcha-plus/logs/`，`--verbose` 显示执行的命令，`--debug` 显示完整错误信息，同一时间只执行一项操作。验证码、二次验证、IP 名单与限流等安全策略只在网页安全控制台中修改。

### 选择组件

首次安装（包括新建 Docker 部署）用一次输入选定组件，回车后直接进入检查和完整计划：

| 输入 | 安装内容 |
| --- | --- |
| 直接回车、`4` 或 `123` | 全部组件（推荐） |
| `1` | 核心扩展 + 天爱运行时 |
| `2` | 核心扩展 + 在线更新授权 |
| `3` | 核心扩展 + Nginx 修复授权 |
| `12`、`13`、`23` | 核心扩展 + 对应的两个组件 |
| `5` | 仅核心扩展 |
| `0` | 返回，不安装 |

安装天爱不会自动把它设为登录验证码；授权 Nginx 修复不会修改 Nginx。没有可用的 HTTPS 站点时，计划会说明原因，其余组件照常安装。安装时选中的授权随同一次确认完成，之后不需要再补做。

显式参数执行同样的单一计划流程。没有交互终端时，备份后加 `--yes` 接受计划，例如标准 Compose 安装：

```bash
curl -fsSL https://raw.githubusercontent.com/nljie1103/electerm-web-captcha-plus/v0.16.0/bootstrap.sh | bash -s -- docker install --compose-file /opt/electerm/docker-compose.yml --yes
```

## 一份计划，一次确认

所有安装、升级、卸载与修复命令都按同一顺序执行：

1. **只读检测。** 识别部署方式、扩展版本、systemd 服务、天爱运行时、在线更新服务及其授权、修复器及其规则，以及 Nginx 站点（标准或宝塔/aaPanel）。读取 root 所有的状态时可能需要输入 sudo 密码；这只是检测所需的身份验证，不代表同意做任何修改。
2. **显示一份计划。** 一次列出：目标部署与版本、保留不变的内容、沿用的已有授权、要安装或升级的内容、新增授权及其限制、迁移、哪些服务会重启，以及备份、验证与恢复方式；本机不可用的功能同时注明原因。
3. **确认一次。** `执行以上全部操作？…(y/N)`：只有输入 `y`（或 `yes`）才执行；其他输入、关闭输入或没有终端都不做任何更改。卸载时改为输入 `UNINSTALL` 或 `PURGE`。不改变任何内容的计划直接显示，不提问；`status` 从不询问。
4. **执行、验证、报告。** 每一步执行前核对主机是否仍与确认时的计划一致；若有变化（站点、修复器或服务不同），立即停止，不再继续修改，并提示重新运行。最后重新检查部署并输出一份结果：全部成功、部分成功（例如核心扩展已安装，但 Nginx 授权失败，并给出原因）或失败（失败阶段、原因、回滚是否已核实、当前运行版本与服务状态）。安装结果还包括登录地址、控制台地址、各项授权、管理命令与日志位置。按 Ctrl+C 中断时同样先回滚再报告。

| 命令 | 确认次数 |
| --- | --- |
| 全新源码或 Docker 安装、新建 Docker 部署、终端升级与回滚（含所选授权、修复器升级、终端修复迁移） | 1 |
| 单独的授权、撤销、修复、重启、恢复、清理 | 1 |
| 卸载 | 1（输入 `UNINSTALL` 或 `PURGE`） |
| `status`、`verify-proxy`、`backup` | 0 |
| 控制台在线更新 | 终端无需确认 |

授权从不静默授予：新授权列在计划的“新增授权”下，已有授权列在“沿用已有授权”下。新的停启授权在安装自身的重启之前写入，由这次重启实际验证，因此宿主只重启一次；安装失败时该授权会被删除。

### 终端显示的内容与日志

执行时，安装器为每个阶段输出一行（`==> …`）及其用时；耗时较长的阶段会在 10、30、60 秒以及之后每分钟提示仍在进行。npm、Docker 与构建工具的输出只写入操作日志；其中某个程序失败时，会连同原因显示它的最后几行。

- `--verbose` 在终端同时显示完整输出。
- 日志为 `~/.local/state/electerm-captcha-plus/logs/<时间>-<进程>-<操作>.log`，权限 0600，已去除密码、令牌与密钥；结果中会给出路径。`electerm-captcha logs installer` 显示最近一份。

### 组件与授权的参数

| 参数 | 只负责 |
| --- | --- |
| `--tianai` | 安装天爱运行时 |
| `--online-update` | 授权从控制台在线更新 CAPTCHA Plus |
| `--web-repair` | 授权控制台的 Nginx 一键修复；不修改 Nginx |

三者互不包含。自 v0.14.2 起 `--online-update` 不再同时授予网页修复；`--no-web-repair` 仍可接受，但已无作用。**升级不加任何参数时，已安装的组件和已有授权原样保留**：未安装的不会安装，已撤销的不会恢复，过期或已使用的网页修复授权不会续期。

`--yes` 供管理员编写脚本时接受所显示的计划而不提问；在线更新不使用它，在线更新没有终端，也不做任何需要授权的更改。

## 下载安装管理器

```bash
git clone --branch v0.16.0 --depth 1 https://github.com/nljie1103/electerm-web-captcha-plus.git
cd electerm-web-captcha-plus
```

未指定 `--version` 时使用当前安装器仓库的已提交 HEAD（不包含未提交的代码）。升级时建议指定精确发布标签。

## 发布签名

自 v0.10.0 起，每个发布标签都由仓库所有者的发布密钥（Ed25519）签名，密钥指纹为：

```text
SHA256:6jRcxpZygFvxY/Raeorho+A5wPsfxfF27AIWMqtmJ0o
```

GitHub 账户 [nljie1103](https://api.github.com/users/nljie1103/ssh_signing_keys) 的签名密钥中列有同一把密钥。自 v0.14.0 起，下载的版本在签名校验通过之前，其中任何内容都不会被执行或安装。已签名的标签确定版本与提交，提交确定全部文件，因此文件被改动、标签被移动、用一个版本冒充另一个版本，以及签名缺失或来自其他密钥，都会被拒绝。

| 执行者 | 受信密钥的来源 |
| --- | --- |
| `bootstrap.sh`（首次安装、一键升级） | `bootstrap.sh` 自身写明的密钥与校验程序摘要 |
| 在线更新、`electerm-captcha` 命令 | 已安装版本中的密钥，绝不使用下载内容中的密钥 |

校验失败时不做任何更改：已安装的版本继续运行，终端说明原因，控制台提示发布签名未通过校验。请不要绕过，先核对 [Release 页面](https://github.com/nljie1103/electerm-web-captcha-plus/releases)，并按 [SECURITY.md](../SECURITY.md) 报告。

覆盖范围与限制：

- **首次安装信任的是 `bootstrap.sh`。** 它经 HTTPS 从 GitHub 获取。如需独立核对，请在可信设备上将脚本中的指纹与上面的指纹、GitHub 账户列出的密钥进行比较。
- **从 v0.13.0 及更早版本升级到更新版本的这一次更新，旧版本不会校验签名**，因为旧版本没有这项功能。使用 v0.14.0 的一键安装命令升级会校验；由 v0.13.0 发起的在线更新不会。此后的每次更新都由已安装的版本校验。
- **回滚目标**：菜单只提供 v0.14.0 及以后、签名有效的正式版本，因为更早的版本自身不校验后续更新的签名。v0.10.0 之前的版本没有签名，命令与在线更新也会拒绝。已有的本地备份按[本地恢复规则](#备份与恢复)处理，不受影响。
- 手动 `git clone` 不做任何校验。运行 `install.sh` 之前请先核对标签：

```bash
printf 'nljie1103 namespaces="git" ssh-ed25519 %s\n' AAAAC3NzaC1lZDI1NTE5AAAAIKaMTru/13DQskVAnExoZ6Uw7By3E/iB/4H89y1O6Jk4 > /tmp/captcha-plus-signers
git -c gpg.ssh.allowedSignersFile=/tmp/captcha-plus-signers tag -v v0.16.0
```

该命令需要 Git 2.34 与 OpenSSH 8.2 或更高版本；安装器自带的校验只需要 Python 3。

**密钥轮换。** 新密钥由一个仍以当前密钥签名的版本公布；安装了该版本的部署此后信任新密钥。跳过该版本的部署会拒绝之后的版本，直到先安装该版本。如果密钥泄露，仓库会发布附有新指纹的安全公告，各部署需要用新的 `bootstrap.sh` 更新一次。

## 已有源码部署

在操作前备份整个宿主数据目录（特别是扩展的 `settings.sqlite` 与 `settings.key`），确保宿主已配置 `ENABLE_AUTH=1`、强 `SERVER_PASS` 与正确的访问来源：建议只使用一个 HTTPS 登录域名并填入 `PUBLIC_ORIGIN`（见[登录域名与多域名](providers.zh-CN.md#登录域名与多域名)）。自动识别当前目录、同级 `electerm-web`、/opt/electerm-web 或 /app/electerm-web；识别不唯一时必须指定路径。

停止宿主后安装：

```bash
./install.sh source install --host /opt/electerm-web --stopped
```

安装器会从 systemd 的 WorkingDirectory 和 ExecStart 匹配宿主；唯一匹配自动使用，未知启动包装器或多服务时需指定 --systemd（或 --stopped）。构建完成后只停启服务一次；没有免密停启授权时 sudo 可能要求输入密码。也可显式指定真实服务名：

```bash
./install.sh source install --host /opt/electerm-web --systemd electerm-web.service
```

默认安装到宿主同级的 `electerm-web-captcha-plus-installed`，可通过 `--extension-dir` 修改。安装器拒绝覆盖自定义 config.js；已经通过旧版手动脚本注册的用户应继续使用原安装目录和手动升级流程，或先安全注销旧扩展再迁移。使用 `--stopped` 时由管理员负责停机和重启。外部环境注入认证参数时可用 `--auth-configured` 确认已配置。请以宿主实际运行用户操作，或确保该用户能够读取扩展及注册文件。需要内置天爱时添加 `--tianai`。

```bash
./install.sh source status --host /opt/electerm-web
./install.sh source upgrade --host /opt/electerm-web --stopped --version v0.16.0
./install.sh source uninstall --host /opt/electerm-web --stopped
```

升级先构建暂存版本，再切换目录，旧版本与当时的安全设置一起保留为[自动备份](#备份与恢复)。标准卸载只注销扩展并撤销授权，不删除代码、配置数据库或 SSH 数据，见[卸载](#卸载)。

### 持久化（源码部署）

CAPTCHA Plus 默认保持注册，上游更新或重启后无需重复操作：

- 宿主从自己的 `config.js` 加载 CAPTCHA Plus，上游 git 不跟踪该文件：`git pull`、`npm ci` 与重新构建都会保留它。扩展本身位于宿主目录之外。
- 使用 `--systemd` 时，安装器添加一个 root 所有的 drop-in：`/etc/systemd/system/<服务>.d/50-captcha-plus.conf`。服务**每次启动**前先运行 `manage-host.js ensure`（恢复缺失的 `config.js`，例如在同一目录重新克隆之后；`config.js` 被替换或宿主登录不再调用扩展时拒绝启动），启动后运行 `manage-host.js verify`（CAPTCHA Plus 必须在 45 秒内在管理路由上响应，否则本次启动失败）。两者都以服务用户身份运行。
- 生成的 `config.js` 在加载 CAPTCHA Plus 前也会检查宿主：登录时不会调用它的 Electerm Web 根本不会启动，而不是只凭密码登录。

因此服务要么带着 CAPTCHA Plus 运行，要么不运行。卸载会在服务重新启动前先移除该 drop-in。没有服务管理器（`--stopped`）时，`config.js` 中的注册仍会在更新和重新构建后保留，但重新克隆后无人恢复。无人值守的在线更新无法安装该 drop-in（需要 root）：若以这种方式从 0.9.0 之前的版本升级，请在终端运行一次安装器。0.9.0 之前的版本不能直接覆盖已受保护的安装；请先卸载，再安装该版本。

## 已有官方 Docker Compose 部署

支持标准 `zxdong262/electerm-web` 服务，工作目录 /app/electerm-web，持久化数据卷 /home/electerm/data，DB_PATH 对应同一路径，已启用宿主认证。建议只使用一个 HTTPS 登录域名并设置 `PUBLIC_ORIGIN`（见[登录域名与多域名](providers.zh-CN.md#登录域名与多域名)）。备份数据卷后执行：

```bash
./install.sh docker install --compose-file /opt/electerm/docker-compose.yml
```

同一项目只有一个符合条件的服务时自动识别；否则用 `--service` 指定。原先使用自定义项目名时必须保持 `--project-name` 一致。若当前目录只有一个标准 Compose 文件，可省略 --compose-file。默认不会更新已经运行的官方镜像；新项目本地镜像不存在时自动拉取指定镜像。

安装器使用同一官方镜像安装依赖，只重建选定服务并进行 HTTP 启动检查；切换失败时尽可能恢复原状。

### 持久化（Docker）

CAPTCHA Plus **注册在部署自己的 Compose 文件中**，因此任何重建方式都会保留它：面板的“重建”或“更新镜像”按钮、`docker compose up`、`docker compose pull && docker compose up -d` 以及主机重启。安装器在服务的 `volumes:` 中、两行标记注释之间加入四个长语法绑定挂载，文件其余内容（包括注释与格式）保持不变：

```yaml
    volumes:
      - ./data:/home/electerm/data
      # BEGIN Electerm Web CAPTCHA Plus: keeps CAPTCHA Plus loaded when the service is recreated; managed by its installer
      - type: bind
        source: "/opt/electerm/.captcha-plus-electerm-web/extension"
        target: /opt/electerm-captcha-plus
        read_only: true
        …
      # END Electerm Web CAPTCHA Plus
```

这些挂载是扩展与生成的 `config.js`（只读）、宿主状态目录 `host/`（只读：容器的部署方式，以及修复后的代理信任），以及在 root 管理的主机上后台使用的私有请求目录。每次修改前先用 `docker compose config` 校验：服务配置除这几个挂载外必须完全一致，否则不写入任何内容。修改前的文件保存在 `.captcha-plus-<服务>/backups/`；卸载时若文件此后未被改动则原样恢复，否则只删除标记之间的行。**编辑该文件时请保留这些行。** 写在一行内的 `volumes`（`volumes: [./data:/home/electerm/data]`）会在原处扩展。无法安全编辑的 Compose 文件（整个服务写在一行内、合并键、`volumes` 取自别名、使用制表符、多文档）会在提问与修改之前被拒绝，并给出需要手动添加的准确内容。

生成的 `config.js` 在加载 CAPTCHA Plus 前会检查镜像：登录时不会调用它的 Electerm Web 镜像不会启动，因此上游镜像更新最多让服务停止，绝不会让它只凭密码运行。在 root 管理的主机上，宿主代理还会守护注册（见下文）。0.9.0 之前的版本通过单独的 `compose.override.json` 注册；升级会把注册移入 Compose 文件，并把该文件移到 `backups/`。0.9.0 之前的版本不能直接覆盖本安装，请先卸载。

```bash
./install.sh docker status --compose-file /opt/electerm/docker-compose.yml
./install.sh docker upgrade --compose-file /opt/electerm/docker-compose.yml --version v0.16.0
./install.sh docker uninstall --compose-file /opt/electerm/docker-compose.yml
```

需要天爱时可附加 `--tianai`。卸载恢复 Compose 文件与原服务，并保留所有数据。对使用额外 Compose 文件、自定义 entrypoint/command、其他数据目录、config.js 挂载或多个副本，安装器不会自动接管，需要人工合并。请勿把另一个项目的 Compose 文件用于已有容器。

## 用 docker run 启动的独立容器

官方镜像直接用 `docker run` 启动、没有 Compose 文件时，用容器名代替 Compose 文件：

```bash
./install.sh docker install --container electerm-web
./install.sh docker upgrade --container electerm-web --version v0.16.0
./install.sh docker uninstall --container electerm-web
```

其他 Docker 命令同样使用 `--container`。安装菜单会自动列出这类容器。

- Docker 不能为已有容器添加挂载，因此安装器按 `docker inspect` 中的原有定义重建它，只增加 CAPTCHA Plus 的挂载和一个标签：名称、镜像、环境变量、命令、数据卷（含匿名卷）、网络与别名、端口、资源限制和重启策略均不变。新容器通过检查之前旧容器一直保留；失败或中途中断时恢复旧容器。
- 没有 Compose 文件可以登记，因此定义保存在 `/opt/electerm-captcha-plus/<容器名>/container.json`（root，0600；其中含容器的环境变量，请像 .env 一样保护）。需要以 root 运行。
- 以后修改容器时照常 `docker rm` 后重新 `docker run`：root 宿主代理发现新容器缺少 CAPTCHA Plus 时，会先停止它，再按您的新定义加入挂载并启动，不会让它只凭密码运行。
- 不支持用 `--rm` 启动的容器（停止时 Docker 会删除它），也不支持属于 Compose 项目的容器（请改用 `--compose-file`）。

## 以 root 管理的 Docker 主机（宝塔 / aaPanel）

本节适用于任何以 root 管理 Docker 的 Linux 主机，不要求安装面板。


大多数 Docker 主机（包括宝塔的 Docker Compose：`/www/server/panel/data/compose/<名称>/docker-compose.yaml`）由 root 管理，官方镜像在容器内也以 root 运行。在这类主机上以 root 运行安装器，可选的宿主组件由 root **宿主代理**承担：

```bash
curl -fsSL https://raw.githubusercontent.com/nljie1103/electerm-web-captcha-plus/v0.16.0/bootstrap.sh | bash -s -- docker upgrade --compose-file /www/server/panel/data/compose/<project>/docker-compose.yaml --online-update
```

**持久化守护。** 在这类主机上，无论是否启用其他功能，宿主代理始终运行并保持 CAPTCHA Plus 注册：Compose 文件中缺少 CAPTCHA Plus 的行时（例如面板保存了自己的副本）把它们加回（同样先校验）；容器在没有 CAPTCHA Plus 挂载的情况下运行时（例如面板用另一份文件重建）按已注册的文件重建；新启动的容器内 CAPTCHA Plus 没有响应时，**停止该容器**，而不是让登录只受宿主密码保护。安装器运行期间它不会动容器。`docker status` 显示最近一次保护动作；卸载会先停止它，再移除注册。

**容器得到什么。** 它自己的私有请求目录（Compose 文件旁的 `.captcha-plus-<服务>/queue` 以读写方式挂载到 `/home/electerm/data/captcha-plus/online-update`），以及上文持久化部分所述的只读挂载。容器从不获得 Docker Socket、特权模式、其他宿主路径或额外能力。宿主代理（`captcha-plus-agent-<id>.service`，root，启用 `NoNewPrivileges` 与内核/命名空间限制）通过不跟随链接的描述符读取该目录，只接受指明操作的小型 JSON 请求（从不接受路径、URL、命令或服务名）。其状态、日志与授权保存在宿主的 `.captcha-plus-<服务>/agent/`（root，0700）。

**能力相互独立。** `agent/capabilities.json` 记录宿主代理可以做什么，每项都需在终端单独授权：

| 能力 | 授权方式 | 允许 |
| --- | --- | --- |
| 在线更新 | `--online-update`，或 `docker authorize-update` | 为已注册的服务安装本扩展的最新正式版本 |
| 后台反向代理修复 | `--web-repair`，或 `docker authorize-repair` | 在授权过期前，把转发到本服务的 HTTPS 站点修复一次 |

在线更新从不修改 Nginx；修复授权从不安装软件；持久化守护不需要其中任何一项。`docker disable-update` 只撤销在线更新，`docker revoke-web-repair` 只撤销后台修复授权，两者都不改动已修复的 Nginx、代理信任与另一项授权；宿主代理会继续守护注册，直到卸载。升级保留授权的现状：未使用的授权保持原到期时间，过期或已使用的不会续期。

**在线更新。** 宿主代理重新确认请求的标签是最新正式版本，在容器内备份 `settings.sqlite` 与 `settings.key`（`captcha-plus/update-backups`），通过 HTTPS 获取指定的附注标签，要求标签信息与 package 版本一致；若某个标签后来指向的提交与本机记录不同则拒绝；然后运行该版本自带的安装器，只以 `--pull never` 重建已注册的服务（保留正在运行的镜像，绝不隐式更新上游 Electerm Web）。之后验证安装与运行版本、注册状态以及管理路由仍需登录；结果与请求不符时用同一安装器回滚。中断的任务不会重放。

**反向代理修复。** 要求：容器只发布在 `127.0.0.1`（例如 `127.0.0.1:5577:5577`），可以连接一个或多个 Docker 网络，Nginx 满足[反向代理 IP 一键修复](#反向代理-ip-一键修复)中的要求，并且 Compose 文件本身没有设置 `PLUS_LOGIN_IP_SOURCE`、`PLUS_TRUSTED_PROXY_IPS` 或 `PLUS_TRUSTED_PROXY_TOKEN`。经 Docker 发布端口的所有连接都来自该网络的网关（例如 `192.0.2.254`；连接多个网络时为容器默认路由所在网络的网关），因此修复只信任这个确切地址，**并且必须同时带有**只有 Nginx 会发送的私有令牌；从不信任整个网段，也从不单独信任转发头。

```bash
# 后台一键修复一次，默认 24 小时内有效（--grant-hours 可设 1–168），仅可使用一次：
bash -s -- docker authorize-repair --compose-file /www/server/panel/data/compose/<project>/docker-compose.yaml
# 或直接在终端修复：
bash -s -- docker repair-ip --compose-file …
# 只撤销后台修复授权，已修复的站点继续生效：
bash -s -- docker revoke-web-repair --compose-file …
# 恢复原始代理配置：还原 Nginx 站点并移除代理信任与授权：
bash -s -- docker revoke-repair --compose-file …
```

（终端修复不需要也不消耗后台授权。以上命令前均需加 `curl -fsSL https://raw.githubusercontent.com/nljie1103/electerm-web-captcha-plus/v0.16.0/bootstrap.sh |`。）修复通过固定的 root 修复器为站点加入私有证明（Nginx 先测试再重载），把对应信任写入 `host/proxy-trust.env`（root 所有，只读挂载，由生成的 `config.js` 读取；Compose 文件中设置的值始终优先），重启容器，并要求真实 HTTPS 链路端到端证明客户端地址；任一步失败全部回滚。后台会显示适用于当前部署的准确 `docker authorize-repair` 命令。

**后台状态。** “访问防护”显示以下之一：*未配置*（没有可信 IP 来源，也无需配置）、*需要配置*（前面有本机代理或 Docker 网关，或白名单需要可信来源）、*已配置，当前连接未验证*（例如请求绕过了 Nginx）、*降级*（代理不再发送私有证明，例如站点配置被重新生成）、*已验证*、*修复失败（已回滚）*。

**不带扩展重建的容器。** 注册位于 Compose 文件中，按它重建会保留 CAPTCHA Plus。以其他方式创建、缺少 CAPTCHA Plus 挂载的容器会由 `docker status` 与安装菜单报告；在 root 管理的主机上，持久化守护会重建或停止它；运行 `docker upgrade` 即可重新注册。

## 新建 Docker 部署

在菜单的部署检测界面选择新建 Docker 部署，填写目录、端口与登录域名并选择组件，即可在一份计划中完成（密码随机生成，保存在权限为 600 的 `.env` 中）。等价的命令：

```bash
./install.sh docker create --directory /opt/electerm --port 8082 --origin https://login.example.com --online-update --web-repair
```

失败时会删除本次创建的目录、容器与数据卷。也可以手动准备：将 [示例 Compose](../examples/docker-compose.yml) 和 [环境变量示例](../examples/docker.env.example) 复制到独立部署目录，将环境变量示例改名为 .env，权限设为 600，填写自己的强密码、登录域名（建议只用一个）和需要的官方镜像标签。示例仅监听 127.0.0.1，适合本地测试或 HTTPS 反向代理。直接通过 HTTP 本地访问时 PUBLIC_ORIGIN 留空；远程 HTTPS 反向代理应填真实 HTTPS origin（无路径、无末尾斜杠）。

```bash
mkdir -p /opt/electerm
cp examples/docker-compose.yml /opt/electerm/
cp examples/docker.env.example /opt/electerm/.env
chmod 600 /opt/electerm/.env
# 编辑 .env 设置 SERVER_PASS 和 PUBLIC_ORIGIN
./install.sh docker install --compose-file /opt/electerm/docker-compose.yml
```

## 使用与限制

重启后登录原版，打开设置 → 登录安全。原生菜单需要包含官方 PR #43 的版本，否则直接访问 /captcha-settings/（有 BASE_PATH 时加前缀）。首次安装不强制启用验证码，按需在后台配置。卸载后扩展的额外认证保护将不再生效；保留官方密码认证。镜像标签与原生设置菜单兼容性独立，安装器不会替用户修改官方源码。

验证码挑战、邮箱验证码、配置存储或更新请求失败时，浏览器只收到状态码，服务端会在宿主日志中写一行，例如 `[CAPTCHA Plus] login captcha-unavailable: Error ENOENT`。可用 `journalctl -u <Electerm 服务名> | grep 'CAPTCHA Plus'` 或 `docker compose logs <服务名> | grep 'CAPTCHA Plus'` 查看。日志只含固定代码与错误类型，不含密码、密钥或错误消息。

测试：`npm run test:installer`（安装器回归，Docker 子进程为模拟）。请先在独立环境验证真实镜像、权限及数据备份，再部署到生产。

## 安全控制台

`/captcha-settings/` 属于打开它的 Electerm 登录会话。宿主对每个页面和每个请求都检查该会话，控制台另有两条规则：

| 规则 | 设置 |
|:---|:---|
| 每个页面、资源和请求都要求管理员账号真实且未过期的 Electerm 登录会话 | 无；不能关闭 |
| 每个会话首次进入控制台时验证一次 Electerm 登录密码 | 访问防护 → **进入安全控制台时验证密码**（`ENABLE_CONSOLE_PASSWORD`），新部署与已有部署均默认开启 |

此后修改任何配置都不再要求密码。验证状态只保存在服务端内存中，只属于当前会话：退出登录、会话过期、重新登录、满 12 小时、服务重启，或有人开启该设置时即失效。同一会话 5 分钟内输错 5 次，或全部会话一分钟内输错 20 次，此步骤会暂时锁定；登录本身不受影响。

即使关闭该设置，以下两类操作每个会话仍需验证一次密码，因为仅凭一个已打开的会话不应足够：显示已保存的密钥，以及启动宿主任务（在线更新、代理修复）。如果修改 SMTP 服务器会把已保存的 SMTP 密码发往别处，则需重新填写该密码，或验证 Electerm 密码。

降低防护的修改（关闭某项验证码、二次验证或进入密码，开放白名单）会列出影响并确认一次。绑定新邮箱或身份验证器仍须输入对应验证码。以上操作均写入审计。

**验证码测试。** “测试已保存的验证码”使用已保存的配置，不会登录，也不会修改任何设置，并分别给出各阶段结果：配置有效；验证平台能响应本服务器（厂商有公开方法时还会确认密钥被接受：Turnstile、hCaptcha、reCAPTCHA）；验证组件已显示；已完成验证操作；服务端核验时平台接受了令牌；整个测试完成。最后两项只由服务端判定。商业验证码在同一域名下的独立窗口中测试，因为厂商组件需要真实的来源与域名；v0.14 及之前它们运行在没有来源的沙箱框架中，Turnstile 与 reCAPTCHA 在其中无法完成。该窗口不能打开控制台页面、读取设置，也不能访问本服务器上测试之外的任何地址。

**邮件分为三步。** 页面分三组、各自保存：*邮件服务器*（SMTP 地址、端口、账号、发件人）；发往任意一个地址的*测试邮件*（最快 15 秒一封，每小时最多 10 封；使用当前填写的内容，无论是否已保存）；以及*邮箱二次登录验证*，只有输入发往该邮箱的验证码后才能开启。配置或测试邮件服务器不会改变任何人的登录方式。验证码有效 5 分钟（`EMAIL_CODE_SECONDS`，60–600 秒），60 秒后可重新发送（`EMAIL_RESEND_SECONDS`，30–600 秒），一次登录输错 5 次即结束，身份验证器的动态码一并计入（`MFA_MAX_ATTEMPTS`，3–10）。邮件语言跟随发起请求的页面。

## 在线更新

登录安全控制台的“在线更新”仅检查 GitHub 正式 Release，忽略 Draft 和 Pre-release。首次安装时选择在线更新组件、使用 `--online-update`，或在菜单“组件管理 → 在线更新”启用；安装器随后注册独立的 systemd 宿主任务服务并开机启动。升级保留现有状态。**在线更新授权只允许更新 CAPTCHA Plus，不包含 Nginx 修复。**源码标准 systemd 服务缺少非交互式停启权限时，本次运行的计划在“新增授权”下列出仅限目标服务的 stop/start 两条命令；确认一次后安装器用 visudo 校验 sudoers，并以安装自身的停启（忽略缓存密码的非交互 sudo，兼容 sudo-rs 和传统 sudo）实际验证。已创建的有效授权直接复用（按 sudoers 列表识别，传统 sudo 与 Ubuntu 26.04 的 sudo-rs 均适用），之后的安装和升级不再询问；更新服务产生新的心跳才报告成功；不授予其他 sudo 或 Docker 权限。以 root 管理的 Docker 主机由 root 宿主代理提供在线更新（见[以 root 管理的 Docker 主机](#以-root-管理的-docker-主机宝塔--aapanel)）；具备 Docker 权限且 UID 与容器设置目录所有者一致的非 root 管理员，仍可使用下文的按用户运行的更新服务。不会向任何人授予 Docker 权限。不满足条件或拒绝授权时，扩展仍正常安装并明确提示。未连接宿主更新服务时可以复制固定版本安装命令。直接升级采用显式启用的独立宿主进程：网页不能提交任意命令、宿主路径或 Docker 参数，也不会直接获得 root 或 Docker socket。

管理员首次配置时，在宿主以实际部署用户获取独立的可信版本仓库（不要使用会在升级时被替换的 installed 目录）。备份宿主数据后，将下面的路径换成实际配置；以 Ubuntu 源码部署为例：

    python3 scripts/update-agent.py --settings-dir /home/ubuntu/electerm-data/captcha-plus --host /home/ubuntu/electerm-web --systemd electerm-web.service

运行者应为非 root 用户，PATH 中需要与宿主兼容的 Node.js 24+、npm、Git、Python 3，且需要目标服务非交互式停启权限，安装器可在明确授权后配置。交互安装器可在管理员确认后配置长期运行的 systemd 服务，权限仅限指定宿主服务；不要授予网页进程通用 sudo 权限。若现有系统策略不允许非交互式停启，继续使用终端安装器。

标准 Compose 的独立宿主进程可使用：

    python3 scripts/update-agent.py --settings-dir /actual/host/data/captcha-plus --compose-file /opt/electerm/docker-compose.yml --service electerm-web

保留实际 Compose 项目名（必要时追加 --project-name）。该进程需要宿主 Docker 权限，配置目录必须与容器内的私有扩展配置目录对应、属主 UID 一致。无法安全共享配置目录的命名卷或容器 UID 不一致时，继续通过终端安装，不要放宽目录权限或挂载 Docker socket。可选 --tianai 用于准备内置 Java 运行时。

在线更新要求当前管理会话、在该会话中验证过一次 Electerm 密码（见[安全控制台](#安全控制台)）以及备份/重启确认。独立进程再次检查正式版本、校验[发布签名](#发布签名)、备份 settings.sqlite 和 settings.key 后调用安装管理器；数据库备份保存在私有 update-backups 目录，仍须自行备份整个宿主数据目录。已有代码保留机制不等于完整宿主回滚。更新期间网页可能短暂断开；任务异常中断后检查宿主日志和状态，不自动重放。失败时控制台显示固定原因（例如下载失败、发布签名未通过校验、健康检查未通过、修复器检查未通过），不包含路径、命令输出或密钥。

源码部署的宿主任务服务同时承担在线更新与网页修复，但每项能力分别授权并写入 root 所有的服务单元（`--no-update`、`--no-repair` 表示未授权）；网页修复另外需要修复器自己的 sudo 规则。撤销一项不影响另一项；两项都撤销后，服务与免密停启权限一并移除。

独立更新服务由宿主安装器或管理员维护，不会由网页自动安装或提权。更新前的备份见[备份与恢复](#备份与恢复)。

在线升级显示阶段，源码升级通过本地 HTTP 健康检查后才完成；激活失败时尝试恢复旧代码。

## 备份与恢复

菜单 4，或 `install.sh source|docker backup`、`restore --backup <编号>`、`clean-backups [--backup <编号>]`。备份只属于当前部署，保存在宿主的私有目录中（目录 0700，文件 0600；Docker 为 `.captcha-plus-<服务>/backups/saved`，源码部署为 `~/.local/state/electerm-captcha-plus/backups`）。它含有加密密钥与验证码凭据，请像密码一样保护。

- **内容**：扩展文件、安全设置数据库及其密钥（验证码与二次验证配置都在其中）、代理信任、版本与注册信息，以及每个文件的校验值。不包含 Electerm Web 自己的数据，请另行备份。
- **手动备份**是完整副本，只会在您选择时删除。**自动备份**在升级、回滚、在线更新与恢复之前创建，新版本通过健康检查后默认保留最近 2 个；可在“备份保留设置”中或通过 `CAPTCHA_PLUS_KEEP_BACKUPS=N`（1–20）调整；`--keep-backups N` 只对本次运行有效，计划中会注明。`--stopped` 模式没有健康检查，因此不清理。
- **恢复**前核对完整性、是否属于本部署、版本是否兼容、数据库与密钥是否匹配，并显示一份计划。恢复会先备份当前状态，完成后检查服务与登录保护；失败时恢复原状。代理信任只在丢失且与现有修复一致时恢复。
- **回滚到正式版本**只使用下载后签名有效的版本；**本地备份**不经过网络，只按其中的校验值核对。更早版本留下的 `*-backup-*` 目录也会列出，标为“未记录校验值”。
- **清理**先列出将删除的每一项。Electerm 数据、其他部署的备份、最近的恢复点以及未完成的恢复所需的备份不会被删除。

## 卸载

| | 标准卸载 | 完全卸载 |
| --- | --- | --- |
| 命令 | `uninstall` | `uninstall --purge` |
| 确认 | 输入 `UNINSTALL` | 输入 `PURGE` |
| 注册、两项授权、宿主服务、CAPTCHA Plus 修改的 Nginx 配置与代理信任 | 移除 | 移除 |
| 扩展文件、天爱运行时、安全设置与密钥、扩展备份 | 保留，重新安装后继续使用 | 删除 |
| 管理工具自己的文件：语言选择与操作日志（`~/.config/electerm-captcha-plus`、`~/.local/state/electerm-captcha-plus`） | 保留 | 卸载最后一个部署时删除，本次操作的日志除外；其他部署仍在使用时保留 |
| Electerm Web 程序、数据、数据卷与管理员密码，系统 Java，无关站点，其他部署 | 保留 | 保留 |

两种方式都显示一份计划、确认一次，结束后确认官方服务已恢复。保留的内容会给出位置与原因。其他部署仍需要时保留 `electerm-captcha` 命令。卸载后登录只受 Electerm Web 自己的密码保护。脚本可用 `--yes` 代替输入。

## 迁移到 v0.16.0

常规升级即可。设置、验证码凭据、授权、备份以及已完成的 Nginx 修复全部保留。

- **源码部署的重启变快，从第二次停止开始生效。** 当前的官方宿主收到 systemd 的停止信号后不会自行退出，普通服务单元因此每次重启都要等待 90 秒再强制结束进程。现在由扩展在以下工作完成后结束进程：正在处理的请求已答复、宿主自身的组件（即其“小组件”，例如文件服务或 SSH 服务）已停止、最后的审计记录已写入，通常需要一到两秒。日志最后一行说明已知的情况：
  - `its components, its answers and the writes of CAPTCHA Plus are finished`：全部完成，退出码 0。
  - `… given up after 8 seconds`：有请求到此时仍未答复，不再等待。`… not finished in time and given up` 与 `… failed, see the log above`：扩展未能完成自己的写入或结束其 Java 进程。以上情况的退出码均为 1，systemd 会把这次停止显示为失败，不影响下一次启动。丢失的审计记录以 `audit-write-failed` 报告。
  - `is still stopping: …`：某个组件需要更长时间，会继续等待，只受服务单元自身的时限（或 Docker 的十秒）约束。
  - `whether its components are cannot be seen with this version`：宿主没有提供这项信息，只为其组件保留一秒。

  正在使用的终端与文件传输没有自然的结束点，与以前一样会随停止而中断。升级时停止的仍是旧版本，所以这一次停止最多仍需 90 秒，计划中会说明。这是服务停止所需的时间，不等于网站无法访问的时间：在一次性环境的一次升级实测中，旧进程在此期间继续应答，登录页无法访问的时间不到 1 秒。卸载后只剩宿主自身，停止又会和以前一样慢。您自己设置的 `TimeoutStopSec` 继续有效，不会被修改。
- 读取安装器输出的脚本：npm、Docker 与构建输出现在写入操作日志；需要在终端显示时请加 `--verbose`。退出码与结果部分不变。
- 退回 v0.15.1 的方式不变（菜单 4）。

## 迁移到 v0.15.0

无需更改配置，已保存的设置、验证码凭据、身份验证器与恢复码全部保留。

- 首次进入安全控制台时会要求输入一次 Electerm 登录密码；不需要时可在“访问防护”中关闭。
- 验证码在服务端接受后统一有效 120 秒（此前为数分钟，且因平台而异）。如访客需要更多时间输入密码，可在“人机验证”中延长至最多 600 秒。
- 只调用管理接口的脚本：不再接受请求中的 `password` 字段作为授权，需先在同一会话中 `POST /captcha-settings/api/session`。
- 退回较早版本：v0.15.0 保存过设置后，较早版本遇到新增字段会拒绝启动，而不是忽略它们。请恢复升级前的自动备份（菜单 4，或 `restore --backup <编号>`），它会同时恢复旧版本及其设置。“回滚到正式版本”会保留当前设置；如果该版本无法读取，安装器会自动退回 v0.15.0。

## 从 v0.14.1 迁移

- 常规升级即可。组件、授权、安全设置与备份保持现状；已有的 Nginx 修复继续生效，已安装的修复器在终端升级时随同更新。
- **脚本**：`--online-update` 不再同时授予网页修复。需要两项的脚本请加上 `--web-repair`；已经授权过的部署不受影响。`uninstall` 的交互确认由 `y` 改为 `UNINSTALL`；`--yes` 照旧可用。
- `revoke-repair` 含义不变（恢复原始代理配置）。只想收回控制台权限时使用新的 `revoke-web-repair`。
- 菜单不再有“指定版本安装”“重新安装当前版本”和“切换部署”。回滚在“备份与恢复”中；切换部署请重新打开菜单，或使用 `--deployment`；重新安装当前版本可运行 `electerm-captcha repair`。
- **回滚到 v0.14.1**：该版本不认识相互独立的授权。源码部署只授权了网页 Nginx 修复、没有授权在线更新时，宿主任务服务会停用，直到再次升级并重新授权；其他情况继续工作。登录保护不受影响。

## 反向代理 IP 一键修复

经反向代理访问时，扩展看到的连接都来自 Nginx（Docker 部署则来自容器网关），不能直接相信浏览器提交的转发头。修复会在该站点的 `location /` 中加入两个只由 Nginx 写入的请求头：访客的真实地址和一个随机私有令牌；扩展只接受来自代理地址、且令牌正确的地址。限流、临时封禁和白名单由此作用于每个访客自己的地址。

适用于普通 Linux、宝塔与 aaPanel，适用于源码部署、Docker Compose 和 `docker run` 启动的独立容器，不依赖面板。Docker 使用自己的命令，见[以 root 管理的 Docker 主机](#以-root-管理的-docker-主机宝塔--aapanel)；以下为源码部署的命令，两者使用同一套 Nginx 分析、修复器和验证。

### 五项操作

菜单“组件管理 → Nginx 反向代理管理”，或对应的命令：

| 操作 | 命令 | 作用 |
| --- | --- | --- |
| 检测与验证 | `verify-proxy` | 只读检查正在运行的 Nginx、站点与监听地址、HTTPS、后端、CDN 设置、修复器、授权与代理信任，并逐个域名做端到端验证；不修改任何内容 |
| 授权网页一键修复 | `authorize-repair` | 安装或升级修复器并授权控制台；不修改 Nginx |
| 立即修复 | `repair-ip` | 在终端完成全部步骤；不需要也不消耗网页授权 |
| 撤销网页修复授权 | `revoke-web-repair` | 控制台不能再发起修复；已修复的配置、令牌与信任继续生效 |
| 恢复原始代理配置 | `revoke-repair`（或 `restore-proxy`） | 还原 Nginx 站点，移除代理信任、修复器与网页授权 |

### 授权与修复是两步

1. **授权**：在宿主终端安装固定的 root 修复器，并允许控制台使用它。授权本身不修改 Nginx。**首次安装时选择了 Nginx 组件即已完成，不需要重复执行**；当时没有选择时，可在菜单中授权，或运行：

        curl -fsSL https://raw.githubusercontent.com/nljie1103/electerm-web-captcha-plus/v0.16.0/bootstrap.sh | bash -s -- source authorize-repair

2. **修复**：在控制台「访问防护 → 反向代理 IP 一键修复」点击「立即修复」（每个会话只需验证一次 Electerm 密码）；或直接在宿主终端运行：

        curl -fsSL https://raw.githubusercontent.com/nljie1103/electerm-web-captcha-plus/v0.16.0/bootstrap.sh | bash -s -- source repair-ip

   两者执行同一任务、使用同一修复器。终端方式显示计划并确认一次后以您本人的 sudo 运行；主机尚无修复器时先安装它，但不授予免密规则。

**控制台中的过程。** 点击“立即修复”之前，页面会说明将重载 Nginx 并重启一次 Electerm Web，所有人（包括您）都会退出登录。执行期间显示各个阶段，且不能重复发起。重启结束您的会话时，页面会说明这是修复的一部分、修复会在宿主上继续完成，并提供登录入口。重启会断开所有登录会话、已打开的终端和正在进行的文件传输。登录并进入控制台之前不显示任何结果；之后控制台首页会写明是哪个部署，以及每个域名的结果：已修复、保持原样（附原因与处理方法），或失败并已回滚。回滚会再次重启 Electerm Web，因此可能需要再登录一次。因其他原因结束的会话，提示与以前相同。

**结果是记录，不是保证。** 控制台显示上次修复的日期与结果，并另外逐个域名说明当前状态：已验证、无法确认、已失效，或未修复（附原因）。“无法确认”表示检查时站点或主机服务没有应答，并不说明修复有问题，也不是重复修复的理由：请确认 Nginx 正在运行、站点可以打开，主机会每分钟再次检查。“已失效”表示站点有应答但不带证明，原因是站点被修改或原始配置已恢复，此时才需要再次修复。`status`、`doctor` 与菜单使用相同的状态。

安装器读取正在运行的 Nginx，找出所有把 HTTPS 流量转发到本服务的域名，在一份计划中列出域名、站点文件、监听地址、真实 IP 来源和授权范围。首次授权时可用 `--domain login.example.com` 只处理一个域名；已有的授权始终跟随 Nginx 中当前的全部站点。

修复步骤：核对授权路由 → 备份 → 写入并用 `nginx -t` 校验 → 重载 Nginx → 更新信任设置并重启 Electerm → 端到端验证。**只有最后的端到端验证通过才报告成功**：修复器从两个不同的本机地址经真实 HTTPS 站点访问，并附带伪造的 X-Forwarded-For、X-Real-IP、CF-Connecting-IP 与私有请求头，必须得到各自真实的地址；同时确认登录页与 WebSocket 的响应与修复前一致。任一步失败都会恢复 Nginx 与信任设置，控制台显示失败阶段、域名和原因。任务中途被中断（崩溃、重启、断电）时，宿主任务进程再次启动后撤销该次修复。验证不要求本机信任站点证书（例如 CDN 源站证书），但会提示。

### 要求

- Nginx 直接运行在宿主上（不在容器中），配置文件及其目录归 root 所有、其他用户不可写。
- 站点有监听 IPv4 的 HTTPS server 块，其 `location /`（或 `location ^~ /`）通过 `proxy_pass` 转发到 `http://127.0.0.1:<端口>`、`http://localhost:<端口>`，或只包含该地址的 `upstream`，并显式设置 `Host` 请求头。
- 源码部署：宿主 `HOST=127.0.0.1`、未设置 `BASE_PATH`、由 systemd 管理。
- 已有授权请勿手动修改修复器或其 sudo 规则。

支持的 Nginx：发行版软件包（/etc/nginx）、宝塔/aaPanel（/www/server/nginx，含面板“反向代理”功能写入的 proxy 目录，以及面板用自己的 init 脚本重启的 Nginx），以及安装在其他路径或由其他服务启动的 Nginx/OpenResty。修复器以 root 核对：正在运行的 master 是系统中唯一执行该程序文件的 root 守护进程，与宿主处于同一命名空间；配置按它自己的 `-p`、`-c` 参数读取；所加载的每个文件和目录（include、通配目录、模块与 Lua 文件）都归 root 所有，且 `nginx -T` 加载的正是这些文件。不执行 init 脚本，不读取 PID 文件。Nginx 以 root 身份读取配置，因此每个配置文件都必须归 root 所有。全新安装的 aaPanel 8.0.9 会把自己的 `vhost/nginx/0.fastcgi_cache.conf` 归属于 Web 服务器用户：此时安装器不做任何更改，并给出该文件与修正命令（`sudo chown root …`），执行后重新运行即可；面板之后会保持该归属。

### server_name 冲突

`nginx -t` 提示 `conflicting server name … ignored` 表示同一地址和端口上有两个 server 块使用了相同的 server_name，Nginx 只使用先加载的那个。

- 与本服务无关的站点之间的冲突不影响修复，也不再显示。
- 本站点生效、只是另有一个被忽略的重复块：照常修复，并列出重复块的文件和行号。
- 生效的是另一个 server 块，而转发到本服务的块被忽略：停止，不做任何修改，列出两处的文件与行号。请从不应使用该域名的 `server_name` 中删除它，再重新运行。扩展不会替您删除任何 server_name。

### Cloudflare、CDN 与负载均衡

Nginx 前面还有代理时，必须先由 Nginx 还原访客地址，否则所有访客会共用上游的地址。修复只接受可验证的设置，并在计划中显示：

- **Cloudflare**：在该站点中为 [Cloudflare 公布的全部地址段](https://www.cloudflare.com/ips/)写入 `set_real_ip_from`，并设置 `real_ip_header CF-Connecting-IP;`。不是来自这些地址段的连接即使带有该请求头，也按连接自身的地址处理。
- **本机或指定地址的负载均衡器**：`set_real_ip_from <确切地址>;` 加 `real_ip_header X-Forwarded-For;`（或 `X-Real-IP`）。
- **PROXY protocol**：`listen 443 ssl proxy_protocol;`、`set_real_ip_from <负载均衡器地址>;`、`real_ip_header proxy_protocol;`。

信任范围过宽（例如 `0.0.0.0/0`）、信任验证所用的地址 127.0.0.2、对 CDN 使用 `real_ip_recursive on` 加 X-Forwarded-For 等设置会被拒绝，并指出指令、文件、行号与改法。控制台若显示当前可信 IP 属于 Cloudflare 或内网，说明上游地址尚未还原。

### 多个域名

指向同一服务的所有域名属于同一个部署，一次授权、一次修复、逐个验证；任何一个域名验证失败都会使整次修复回滚并指出该域名。无法安全处理的域名会保持原样，并在计划、终端结果和控制台中列出原因，不会被静默跳过。之后新增域名，重新运行 `authorize-repair` 或 `repair-ip`；删除其中一个域名不影响其余域名。同一主机上的多个部署（源码或 Docker）按后端端口区分，分别授权、分别修复，互不影响。[建议每个部署只使用一个 HTTPS 登录域名](providers.zh-CN.md#登录域名与多域名)。

### 修复器升级

终端升级会在同一份计划中更新已安装的修复器，不增加任何权限，也不需要另外运行授权命令。网页在线升级没有 root 权限，不会替换它；控制台显示它的状态并给出适用于本机的命令：

| 状态 | 含义与处理 |
| --- | --- |
| 来自旧版本 | 仍可使用，但不含本版本的修正。终端升级、授权与“立即修复”都会顺带更新它，授权范围不变 |
| 必须升级 | 协议不兼容（v0.6.x）。已完成的修复继续生效；重新运行授权命令 |
| 与任何发布版本都不一致 | 已被修改或损坏，不会使用。先运行 `revoke-repair`，再重新授权 |
| 缺少 | 重新授权以安装 |

安装器只替换与某个正式版本完全一致的修复器。它只能执行 check、status、inspect、apply、rollback、commit 六种固定操作，站点与路由固定在 root 所有的计划文件中；网页不能传入域名、命令或文件路径，也不会得到通用 sudo 权限。

### 修复之后

控制台持续检查当前连接：站点配置被面板重新生成、令牌缺失或代理地址改变时显示“降级”并说明原因，重新修复即可。Docker 网络重建后网关改变时，root 宿主代理会自动更新信任地址（令牌不变）。修复本身在服务重启、容器重建、主机重启和在线升级后保持有效。

成功后刷新控制台，对照自己的公网出口地址确认“当前可信 IP”，再按需添加白名单。修复从不自动启用白名单，也不添加任何 IP。不要把 CDN 或共享代理的地址加入白名单。

### 恢复原始代理配置

与撤销网页修复授权不同，这一操作会还原代理。按指定 systemd 服务卸载，或运行

    curl -fsSL https://raw.githubusercontent.com/nljie1103/electerm-web-captcha-plus/v0.16.0/bootstrap.sh | bash -s -- source revoke-repair

会先删除免密规则，再以您的 sudo 恢复 Nginx 站点，删除私有 include、修复器、计划文件和备份；若 .env 中的代理配置仍是授权时的值，一并删除。若管理员在修复之后改过同一位置，会在修改任何内容之前停止并说明冲突。

### 限制与手动配置

已转发到本服务但无法修复的站点会被列出，并给出所在文件、各自的原因和处理方法：没有 HTTPS 监听、域名只写成正则表达式、只转发子路径或由正则表达式 location 转发，或 `proxy_pass` 附加了路径。这类站点从不被修改。

以下情况需要手动配置：Nginx 运行在容器中、站点只监听 IPv6、域名只由正则表达式 server_name 匹配、`location /` 以外的转发方式、嵌入式 Perl，以及设置了 `BASE_PATH` 的部署。手动方式：设置 `PLUS_LOGIN_IP_SOURCE=trusted-proxy`、精确的 `PLUS_TRUSTED_PROXY_IPS` 和随机的 `PLUS_TRUSTED_PROXY_TOKEN`（64 位十六进制），并让代理写入单值 `X-Electerm-Client-IP`（访客地址）与 `X-Electerm-Proxy-Token`；令牌只能保存在宿主和代理中，不得输出给网页。不设置令牌时，代理必须覆盖而非追加单值 `X-Forwarded-For`。

## 管理命令 electerm-captcha

交互安装或升级成功后，安装器在同一份计划中安装管理命令，并在结果末尾显示：

    Electerm Web CAPTCHA Plus 安装成功。
    随时打开管理菜单：electerm-captcha
    查看可用命令：electerm-captcha help

以 root 安装时命令位于 `/usr/local/bin/electerm-captcha`，否则位于 `~/.local/bin/electerm-captcha`（不需要 sudo；该目录不在 PATH 中时结果会给出完整路径）。它只是一个小启动器，运行已安装扩展副本中的 `scripts/manage_cli.py`，因此离线可用，也不需要 Electerm Web 正在运行；打开菜单不会重新安装任何东西。以 root 运行时，它只执行属于 root 且组和其他用户不可写的副本。

| 命令 | 作用 |
|:---|:---|
| `electerm-captcha` | 打开管理菜单（与安装菜单相同） |
| `help` / `version` | 帮助；命令与各部署的扩展版本 |
| `status` | 与主菜单相同的状态信息和警告（只读） |
| `doctor` | 全面健康与安全检查：核心服务、组件与授权、网络安全、每种验证码与二次验证（只读，不唤醒天爱；探测正常不等于真实验证通过） |
| `limits [status]` | 限流与资源保护：从状态文件读取限制、当前用量与拒绝统计（只读） |
| `logs [来源] [-n 行数] [-f]` | 日志：`service`、`installer`、`agent`、`update`、`repair`、`tianai`；全部脱敏，包括持续跟踪（只读） |
| `config` / `config language zh\|en` | 显示部署记录与路径；设置语言 |
| `update [vX.Y.Z]` | 升级到最新（或指定）正式版本，组件与授权保持现状 |
| `repair` | 重新安装当前版本并重新注册（设置与数据保留）。与 Nginx 无关：[反向代理修复](#反向代理-ip-一键修复)是 `repair-ip`，或控制台中的“立即修复” |
| `recover-captcha [平台]` | 当所有人都无法通过登录验证码时，在宿主机上把它更换为 ALTCHA；见[没有可用的登录验证码](#没有可用的登录验证码) |
| `restart` | 重启 Electerm Web 服务（确认一次） |
| `uninstall` | 标准卸载（安装器的计划，输入 `UNINSTALL` 确认一次） |

有多个部署时，用 `--deployment 编号或路径` 选择（编号见 `status`）；只读命令默认列出全部。`status` 不需要 sudo 密码：无法从 Nginx 读取的域名取自部署自己的记录并注明来源；看不到的 Nginx 会如实说明，而不是报告为不存在。`update`、`repair` 需要访问 GitHub：它们把对应的正式版本下载到私有临时目录，再运行该版本的安装器，计划与确认与终端安装完全相同；`--yes` 表示接受显示的计划。安全设置仍在后台安全控制台修改。卸载最后一个部署时一并删除该命令；不是本安装器写入的同名文件从不覆盖或删除。在线更新工作进程不会安装或修改该命令。

## 没有可用的登录验证码

平台账号被停用、密钥被删除或网络被阻断时，可能没有人能完成登录，也就无法进入能够更改它的控制台。请在宿主机运行：

    electerm-captcha recover-captcha

（或 `install.sh source|docker recover-captcha`）。它显示一份计划并确认一次。所有依赖外部平台的登录验证码会更换为 ALTCHA：由本服务器生成和校验，并先通过自检；只指定失效的平台时（例如 `recover-captcha turnstile`），其余可用的验证码保持不变。执行时先备份安全设置，重启一次 Electerm Web，再检查登录页；任何一步失败都会恢复原来的验证码。登录密码、二次验证、白名单、限流与全部已保存的密钥保持不变，不显示任何密钥，更改会写入安全审计。该命令不能关闭验证码。

ALTCHA 的防自动化能力弱于商业验证码。登录后请在控制台“人机验证”中修正并测试原平台，然后换回。

## 验证码有效期与重试

服务端接受的验证码在**验证码验证有效期**内有效（控制台：人机验证；`CAPTCHA_VALIDITY_SECONDS`，60 至 600 秒，默认 120 秒），所有验证平台一致。有效期从本服务器接受验证时开始，且不会延长。它不是厂商令牌的有效期：令牌只在厂商规定的时间内向厂商核验一次，再次出现即拒绝。

- 每项验证码有各自的状态和计时。某一项过期时只需重做该项，其他项保持不变；全部过期时，全部留在页面上并可重新完成。
- 登录页显示剩余时间。过期的项会说明并提供重试；页面可见时，商业验证组件会自动恢复。电脑休眠或断网之后，页面会重新检查。
- 登录前一刻验证码过期不算密码错误：密码保留，只重做过期的项。
- 尚未作答的挑战另行计算：字符图片或滑块可在两分钟内作答，之后提供新的。**换一张**或点击图片可随时更换。
- 商业验证平台使用自己的加载、等待和成功状态，本扩展不再叠加；只有组件 8 秒仍未出现或失败时才给出提示。
- 同一浏览器以最后打开的登录页为准；较早的标签页会提示需要重新完成验证码。
- 第二步验证有自己的期限（5 分钟；邮件验证码更长时与其一致）。验证码在此期间过期不会再次要求，因为它们已随正确的密码一并使用；第二步结束后，需从全部验证码重新开始登录。
- 修改有效期只对新的挑战生效；保存设置会使所有未完成的挑战失效。

## 验证码可用性与备用验证

扩展在后台独立检测已启用的验证码服务（默认开启，后台「人机验证码 → 可用性与备用验证」）。状态为 未知、正常、休眠、启动中、异常（观察中）、不可用、恢复中、配置错误。

- 只有监测自身的探测会改变状态。用户答错、令牌被拒绝、刷新或伪造字段都不算故障；登录请求最多只能请求提前探测一次（同一服务至少间隔 10 秒）。
- 连续失败达到阈值（默认 3 次）才判定不可用；本机过载（事件循环延迟或负载过高、签发预算接近上限）时的失败视为“无法判断”，攻击者因此无法靠制造负载触发切换。
- 内置天爱可自动恢复：在每个周期（默认 300 秒）内最多重启有限次数（默认 3 次），仍失败才判定不可用。
- 商业验证码（Turnstile、hCaptcha、reCAPTCHA）只在开启备用验证后才探测，且最多每 5 分钟一次（探测会调用供应商的校验接口，reCAPTCHA Enterprise 可能计费）。腾讯云与极验没有可用的健康信号，从不切换。

**备用验证默认关闭。** 管理员开启后（开启时会提示其强度较弱），某个已确认不可用的验证项会临时改由独立的字符验证码承担：

- 商业验证码只在预期已获该平台授权的登录域名上才会替换。未列出或无法判断的域名，即使平台确实发生故障也没有备用验证码；域名不匹配、密钥无效或配置错误从不视为故障（见[登录域名与多域名](providers.zh-CN.md#登录域名与多域名)）。
- 其他验证项照常保留，全部仍须通过；天爱“全部通过”模式的每个子类型各占一个验证项。
- 每个备用验证码有自己的答案、编号与有效期，只能满足它所替代的那一项，且只能使用一次。由哪种方式承担某一项只由服务器记录决定，浏览器提交的任何字段都无法改变。
- 顺序：原验证码 → 有限的自动恢复 → 原生字符验证码 → 纯 JavaScript 字符验证码 → 拒绝登录。纯 JavaScript 版本只使用 Node 内置模块（zlib 生成 PNG、crypto 随机数、内置点阵字形），不依赖原生模块、字体或网络；安装时会自检两种渲染器。
- 服务连续通过多次检测（默认 3 次）后才恢复原验证码，避免反复切换。
- 登录页显示“部分验证码服务暂时不可用，已临时切换至备用验证方式。”，并标明备用项代替的是哪个验证码。

所有状态变化、恢复尝试与切换都写入安全审计（同一事件最多每 10 分钟一条），不包含答案、令牌、密钥或地址。高级参数（检测间隔与超时、失败与恢复阈值、恢复次数与周期）在同一栏目中，也可通过 `.env` 的 `CAPTCHA_*` 字段设置初始值。

## 内置天爱运行时

内置天爱是扩展启动的 Java 进程。后台「天爱运行时」可设置：

- **空闲休眠**（默认开启）与休眠前的空闲时间（5、10、15、30、60 或 120 分钟，默认 15）。仍可能被验证的已发出挑战会让服务保持运行，休眠不会使正在作答的用户失败。
- 关闭休眠时服务常驻，异常退出后自动重启（间隔逐步加长）。
- 状态：运行中、休眠、启动中、停止中、错误、未启用；以及最近活动、最近启动、最近就绪、最近错误、未完成的验证与内存占用。

唤醒时，第一位访客看到“正在启动验证码服务”的提示，请求在服务就绪后成功返回。同时到达的请求共享同一次启动，不会产生重复或孤立的 Java 进程；启动有次数上限（10 分钟内 5 次），失败后短暂退避；健康监测的探测从不唤醒休眠中的服务。就绪的标准是：报告端口、通过健康检查，并为每个已配置的类型生成一次挑战（预热），整个过程有 45 秒上限。

**此前空闲后失败的原因（已在 Instabox 上测得）。** v0.9.1 在 Java 报告就绪后只给健康检查 3 秒、启动整体 15 秒，失败后 5 秒内的请求一律直接失败。在 CPU 受限（5%）的主机上，空闲后的冷启动在健康检查阶段超时，3 次试验中 2 次首个请求失败，随后的请求在冷却期内继续失败。v0.10.0 使用有上限的启动预算、预热与缓存的 Java 路径，同样条件下首个请求成功（详见发布说明中的测量数据）。

**天爱的支持范围。** CAPTCHA Plus 可安装在任意目录；但在宝塔面板会重置权限的目录树内（例如 `/www/server/panel/data/compose/<项目>`）天爱不受支持，即使 Java 仍能运行也保持禁用。请部署在这些目录之外，例如 `/www/docker/<项目>`。在受管目录内安装时，安装器会提示并跳过天爱运行时，安装照常成功；在其他位置，天爱安装或自检失败仅作为警告，绝不导致安装失败。详见[CAPTCHA Plus 与天爱的支持范围](compatibility.zh-CN.md)，其中包括迁移步骤与故障排查。

**使用哪个 Java。** 仅使用 `--tianai`（或 `npm run setup`）下载的内置运行时：固定版本的 Temurin 21 安装包，经 SHA-256 校验，并逐个文件记录在 `.runtime/jre.manifest.json` 中。每次启动前会按该记录检查运行时（文件缺失或被修改，可执行文件失去执行权限），并按 `runtime/SHA256SUMS` 检查天爱 JAR；检查失败时天爱保持关闭并显示原因，安装器的下一次更新会从已验证的安装包替换运行时。运行时不会修改任何文件权限。仅在设置 `TIANAI_ALLOW_SYSTEM_JAVA=1` 时才使用系统 Java（`JAVA_HOME` 或 `PATH` 中的 `java`）。

**无法运行时，** 控制台会用文字说明原因与处理方法，宿主机上的 `doctor` 同样如此：缺少 Java、文件损坏、不可执行、**属于其他用户**（例如用 sudo 复制过，或面板的权限任务所致），或位于**只读存储**上。`electerm-captcha repair` 会用已验证的安装包重新安装运行时，不改动其他任何文件的所有者与权限；只读存储需要先改为可写，或移动部署。Docker 容器重建后，宿主约在一秒内完成登记；在此之前天爱保持关闭，控制台显示正在确认部署位置，最长 30 秒。真正的限制会在安全审计中写入一条记录，解除时再写入一条。

## 源站加固

扩展在服务端强制执行验证：登录接口在宿主密码之前校验回执，验证码供应商的主机名与动作来自可信配置，校验失败或无法校验时一律拒绝（fail closed）。不可信的请求头从不影响白名单或其他豁免。但若攻击者能绕过反向代理直接访问源站端口，凡是依赖“由代理提供”的属性（真实客户端地址、仅允许经过 CDN 的访问）都会失效。建议：

1. Electerm Web 只监听回环地址（`HOST=127.0.0.1`，Docker 发布为 `127.0.0.1:端口:端口`），对外只开放 Nginx。
2. 使用 CDN 时，在源站防火墙只放行 CDN 的回源地址，并启用回源认证（例如 Cloudflare Authenticated Origin Pulls），或使用 Cloudflare Tunnel 等不开放入站端口的方式。
3. Nginx 为未知主机名设置默认 server（`return 444` 或拒绝），避免通过 IP 或其他域名访问到登录页。
4. 白名单只信任经过验证的来源地址；不要把 CDN 或共享代理的地址加入白名单。

安装器从不修改防火墙或 CDN 设置；以上需管理员自行配置。

## 持久化的剩余窗口（Docker）

当面板或他人从不含 CAPTCHA Plus 挂载的 Compose 文件重新创建容器时，容器内根本没有扩展，任何容器内的机制都无法阻止它以官方方式启动。以 root 管理的主机上，宿主代理（持久化保护）订阅该服务的容器启动事件并立即检查（另有每隔几秒的定期检查作为后备）：发现容器未加载 CAPTCHA Plus 时立即终止它，通常在官方服务开始响应之前完成；随后恢复 Compose 文件中的注册并重建容器，无法恢复时保持停止，宁可无法登录也不只凭密码登录。自 v0.11.1 起，持久化保护只重建由本部署自己的 Compose 文件创建的容器：由其他文件（其他位置的副本、已迁移的部署，或项目名相同的另一个部署）创建的容器绝不会被拉回本部署。这样的容器若不含 CAPTCHA Plus 挂载，会被停止并保持停止，`electerm-captcha status` 会显示它来自哪个文件（来自其他文件但已加载 CAPTCHA Plus 的容器保持运行，后台会显示该冲突）；请从已注册的文件重建它，或移除不再使用的那个部署的宿主代理。安装器运行期间同样如此：此时持久化保护只终止这样的容器，待安装器结束后再重建（v0.10.0 之前它会等待，期间登录只受密码保护数秒）。集成场景 `docker-host` 在这些重建过程中每 0.2 秒检查一次已发布端口，其中一次是在安装器持有锁时重建；只要有一次检查发现未加载 CAPTCHA Plus 却能登录，发布即被阻止。**威胁边界：**这是持久化保护在所有实测中都赢下的竞争，而不是保证：扩展无法阻止一个不加载它的容器启动，在严重过载的主机上官方服务可能先于终止开始响应。非 root 管理的 Docker 部署没有宿主代理，只能在下次安装或手动重建时恢复。消除这一边界的方法：Electerm 只在回环地址发布端口并置于有独立认证的反向代理之后、使用强 `SERVER_PASS`，并且不要用不含标记行的 Compose 文件副本重建容器。

## 登录保护

各类登录请求各有限制，均不替代宿主密码。

| 请求 | 限制 |
|:---|:---|
| 获取验证码 | 扩展按已验证客户端、IPv6 前缀、会话与全局的签发限制，以及按服务商的资源预算（[rate-limiting.zh-CN.md](rate-limiting.zh-CN.md)） |
| 完成单个验证码步骤 | 挑战有有效期且绑定浏览器；更换本地挑战按一次签发计算，重新显示商业验证组件按一次重新生成计算 |
| 未完成验证码即登录 | 扩展的登录限流、地址封禁（启用时）与宿主自身的退避（见下文） |
| 密码错误，或邮件、TOTP 验证码错误 | 按账号退避、地址封禁、全局暂停（均在启用时）与宿主自身的退避 |

- **地址封禁**（`ENABLE_LOGIN_IP_BAN`）：同一地址在时间窗内失败过多即被封禁，是否在白名单中都一样。IPv6 地址连同其网段一起封禁（`RL_IPV6_PREFIX`，默认 /64）。
- **可信 IP 来源。** `direct` 只在 TCP 对端不是本机中转时才把它当作客户端：回环地址，以及容器内的容器网关（本机代理或 Docker 发布端口的所有访客都共用它）从不被当作访客，后台改为显示“本机代理对端”。`trusted-proxy` 只接受精确的对端地址；容器网关只有在同时带有私有代理令牌时才被信任。云验证码供应商收到的是已验证的客户端地址（未验证时为 TCP 对端），从不是转发头。
- **全局暂停**（`ENABLE_LOGIN_GLOBAL_PAUSE`）：所有地址在时间窗内失败过多即暂停全部登录。只统计已完成验证码之后的失败，因为未完成验证码的请求没有任何成本。经可信 IP 来源核实、位于 IP 白名单中的地址不受全局暂停影响，但仍须输入密码，其自身的地址封禁照常生效。可信代理之外的转发头永远不会被当作白名单地址。

## 已知限制：代理之后的宿主登录退避

官方宿主自带登录退避（`src/app/lib/browser-auth.js`，自 2026-11-25 至少到 6.8.9（提交 006a58b）未变，包括所有固定测试的宿主）。它按 TCP 对端地址统计失败：15 分钟内失败 5 次后返回 429，先等待 1 秒，逐次翻倍，最多 60 秒。

- 直接对外提供服务时，每个客户端各有独立额度。
- 位于 Nginx 之后时，所有访问者都从 127.0.0.1 到达宿主，共用同一额度。任何人的失败（包括扩展因未完成验证码而拒绝的请求）都会让所有人等待，白名单管理员也不例外；每分钟一次失败即可让退避保持在 60 秒。集成场景 `login-limiter` 用官方宿主、Nginx 与本扩展复现了这一行为。
- 扩展无法改变这一点：宿主会统计密码之前的任何拒绝，而扩展不修改宿主代码。彻底解决需要宿主按已验证的客户端地址统计退避。
- 自 v0.12.0 起，扩展自己的登录限流会在校验密码之前按已验证客户端以 429 拒绝洪泛请求；这些拒绝同样计入宿主退避，因此在未配置可信 IP 来源的代理之后仍会让所有人等待。在宿主之前使用 Nginx `limit_req` 可以让洪泛请求根本到不了宿主（见 [rate-limiting.zh-CN.md](rate-limiting.zh-CN.md) 的“上游防护”）。

在此之前可以：

1. 管理员从固定网络登录时，在 Nginx 中限制访问（`allow`/`deny`），或置于 VPN、访问网关之后。这是唯一完整的防护。
2. 需要恢复时重启服务（`sudo systemctl restart electerm-web.service`），这会清除退避，并使所有人退出登录。
3. 留意宿主日志：代理之后连续出现 `Login failed from 127.0.0.1`，说明有人在消耗共用额度。

## 部署用户的权限

Electerm Web、启用时的本地终端与宿主任务服务都以部署用户运行。安装器只在您授权后增加两项权限：免密码停止、启动这一个服务单元（在线更新或网页修复需要），以及 root 修复器的固定操作（仅网页修复需要）；撤销对应能力时一并移除。

如果该用户本已可以免密码以 root 运行任意命令（云镜像常会创建含 `NOPASSWD:ALL` 的 `/etc/sudoers.d/90-cloud-init-users`），计划会在 **注意 / Caution** 中说明：此时以该用户运行的一切都等同于 root，有限的授权不会增加隔离。安装器从不修改或删除这类规则。

如需更强的隔离：移除免密码规则，保留需要密码的 sudo 用于管理；除非需要本地终端，保持 `DISABLE_LOCAL_TERMINAL=1`；并启用 TOTP。以独立服务用户运行 Electerm Web 不在安装器的管理范围内：安装器把权限授予运行它的用户，因此这种布局属于手动部署，需要单独评估。
