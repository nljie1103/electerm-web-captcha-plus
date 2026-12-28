# 支持范围：部署方式、宿主版本与天爱

[English](compatibility.md)

两个问题的答案不同：

| | 支持的位置 |
|:---|:---|
| **安装 CAPTCHA Plus**（扩展、控制台、MFA、访问控制与远程验证码） | 任意目录，包括宝塔面板管理的目录。安装器从不因位置拒绝安装。 |
| **内置天爱验证码**（由扩展启动的 Java 进程） | 仅限宝塔会重置权限的目录树之外。在这些目录内天爱不受支持并保持禁用，即使其 Java 运行时当前权限正确。 |

**推荐：** 将 Electerm Web（其 Compose 项目或源码目录）部署在宝塔受管目录树之外，例如
`/www/docker/<项目>`、`/opt/<项目>` 或 `/srv/<项目>`。不要使用宝塔自带 Docker Compose 项目的默认位置
`/www/server/panel/data/compose/<项目>`。

## 原因

宝塔会按自己的计划重置部分目录树的属主与权限：其 `class/jobs.py` 中的 `files_set_mode()` 会对这些目录执行
`chown -R root:root` 与 `chmod -R 600`，通常在面板重启后运行，每天最多一次。位于其中的 Java 运行时会在下一次运行时
失去执行权限，天爱随即无提示地失效。CAPTCHA Plus 不与之对抗：不定期修复权限，也不改变宝塔的行为，而是把这些目录视为
不支持天爱的环境。

CAPTCHA Plus 的其他功能在这些目录内照常工作：其文件只需可读，均不需要执行权限。

## 如何判定位置

判定依据部署目录解析符号链接后的**真实路径**，按路径分段比较（因此 `/www/server/panel2` 不在 `/www/server/panel` 内）：

- 存在 `/www/server/panel/class/jobs.py` 时视为已安装宝塔。面板不允许普通用户查看该目录，因此被拒绝访问同样视为已安装。
- 受管目录为 `runtime/protected-paths.json` 中的列表（`/www/server/panel`、`/www/backup`、`/www/enterprise_backup`、
  `/www/panel-static`、`/www/server/total`、`/www/server/speed/total`、`/www/server/cron`、`/www/server/stop`、
  `/www/server/redis`、`/www/server/phpmyadmin`、`/www/server/coll`、回收站与宝塔会话目录），以及已安装的 `jobs.py`
  中每个递归整树条目（只读取，不修改）。
- 实际存放在受管目录内的部署即使经由外部链接访问也属于受管；受管目录内指向外部的链接则不属于（`chmod -R` 不跟随链接）。
- 受管根目录本身若是链接（例如 `/www` 位于另一块磁盘），其目标同样受管。

Docker 部署：容器看不到宿主路径，因此安装器与宿主代理会为某一个容器写入 `host/environment.json`。容器只信任为其自身
容器 ID 写入的记录；为其他容器（部署副本、旧容器）写入的记录视为未确认，直到本部署的宿主代理更新它。源码部署由扩展
自行判定其所在目录。

## 天爱状态

控制台（验证码页 → 天爱运行时，以及部署页 → 部署位置）显示以下状态之一：

| 状态 | 含义 | 处理 |
|:---|:---|:---|
| `supported` | 位置受支持，运行时检查通过 | 无需处理 |
| `protected_environment` | 部署位于宝塔受管目录内 | 使用远程验证码，或部署到目录树之外（见下文） |
| `pending` | 新容器尚未由宿主登记，在此期间天爱保持关闭 | 无需操作，约一秒，最长 30 秒 |
| `unknown` | 无法确认位置（例如没有此容器的宿主记录） | 检查宿主代理是否运行 |
| `restricted` | 登录未选用天爱 | 在验证码页选用 |
| `runtime_missing` | 未安装内置 Java 运行时 | 运行安装器更新（或 `npm run setup`） |
| `permission_denied` | 内置 Java 或其路径上的目录无法执行或进入，或属于其他用户；控制台会说明是哪一种 | 运行 `electerm-captcha repair`，它会从已验证的安装包替换运行时 |
| `integrity_failed` | 内置运行时或天爱 JAR 与安装时不一致 | 运行安装器更新 |
| `unavailable` | 此处无法运行 Java（架构、依赖库、版本、启动失败） | 查看显示的原因与[天爱运行时](install.zh-CN.md#内置天爱运行时) |

位置约每分钟重新检查一次（未确认时更快）；Docker 下宿主代理按同样的频率刷新记录，因此变化会在约两分钟内生效。部署移出受管目录后，经过该检查且运行时的权限、完整性与健康检查通过，
天爱即可重新使用；这一判定本身无需重新安装。运行时不会修改任何文件权限。

天爱不可用期间，其他已选验证码照常工作。要求天爱的登录会被拒绝（失败即关闭），除非您开启了按验证项替换的备用字符验证码
（验证码页 → 可用性与备用验证）；CAPTCHA Plus 不会自行降低登录强度。

## 在受管目录内安装

安装会成功。安装器会提示此位置不支持天爱，并跳过天爱运行时安装与自检，同时记录您选用了天爱。在受支持的位置，天爱安装
或自检失败也只作为警告报告，不会导致安装失败。

## 将 Docker 部署移出受管目录

Docker 对每个 Compose 项目与服务只保留一个容器，而旧位置的宿主代理会按旧 Compose 文件管理它。请按以下顺序迁移
（在您删除前旧目录保持不变）：

1. 备份旧项目目录，包括其中的 `.captcha-plus-<服务>/` 目录。
2. 将项目复制到新位置，并更新新 Compose 文件中的 CAPTCHA Plus 挂载；或从不含 CAPTCHA Plus 行的 Compose 文件副本开始。
3. 停止并禁用旧宿主代理：`systemctl disable --now captcha-plus-agent-<id>.service`
   （`systemctl list-units 'captcha-plus-agent-*'` 可列出）。迁移完成前保留其单元文件。
4. 从新文件创建容器但不启动：`docker compose -f 新目录/docker-compose.yml up --no-start --force-recreate <服务>`。
5. 针对新文件运行安装器：`install.sh docker upgrade --compose-file 新目录/docker-compose.yml`（全新副本用 `install`）。
   若复制的运行时已失去权限，它会安装经过验证的 Java 运行时。
6. 查看控制台部署页：真实路径、Compose 文件与每个挂载都应指向新位置，天爱应显示 `supported`。
7. 不再需要旧位置后，在旧位置卸载 CAPTCHA Plus。

若跳过第 3 步，安装器会拒绝为同一 Compose 项目与服务添加第二个宿主代理，并给出旧代理名称。宿主代理绝不会按自身 Compose
文件重建由其他 Compose 文件创建的容器，而是在日志与控制台中报告冲突。

## 故障排查

| 现象 | 原因与处理 |
|:---|:---|
| 天爱显示“不支持：宝塔管理目录” | 部署的真实路径位于受管目录内。使用远程验证码或迁移部署（见上文）。 |
| 天爱原本可用，面板重启后失效 | 旧版本在宝塔权限重置后的典型表现。本版本在此类目录内保持天爱禁用；请将部署移出。 |
| Docker 下天爱显示“环境未确认” | 容器启动 30 秒后宿主仍未登记它（在此之前控制台显示“正在确认部署位置”）。本部署的宿主代理很可能没有运行。检查 `systemctl status 'captcha-plus-agent-*'`。 |
| 控制台报告另一个 Compose 文件或宿主代理 | 两个部署在管理同一 Compose 项目与服务。移除不再使用的那个（`install.sh docker uninstall --compose-file 旧文件`）或禁用其代理。 |
| 安装器提示容器由其他 Compose 文件创建 | 按上文第 3 至 5 步处理。 |
| 天爱显示“完整性校验失败”或“权限被拒绝”，包括运行时属于其他用户的情况 | 运行 `electerm-captcha repair`。它会从固定版本、带校验的安装包替换内置运行时，不会原地修改所有者或权限。位于只读存储时，请先将存储改为可写或移动部署。 |
| 迁移后天爱显示“缺少 Java 运行时” | 在受管位置安装时跳过了运行时。在新位置运行 `electerm-captcha repair`。 |
| 希望使用系统 Java 而非内置 Java | 在宿主环境中设置 `TIANAI_ALLOW_SYSTEM_JAVA=1`。此时其来源与完整性由您负责。 |

## 已测试的 Electerm Web 版本

| 版本 | 来源 | 用途 |
|:---|:---|:---|
| 6.8.9 | 源码 [`006a58b`](https://github.com/electerm/electerm-web/commit/006a58b662011c45e80cf17dfdd17be6cf27d534) | 当前最新的已测试源码版本：单元、浏览器、源码安装与反向代理集成测试 |
| 6.8.6 | 官方镜像 `zxdong262/electerm-web:6.8.6` | 当前最新的已测试官方镜像：Compose、root 宿主代理与 `docker run` 集成测试；新建部署默认使用此标签 |
| 6.6.6 | 源码 `5785b2c` | 单元测试 |
| `f9bca38` | 源码（上游 PR #43，原生设置菜单） | 单元测试与其余集成测试 |
| 6.3.6 | 源码 `0ea3040`、官方镜像 `6.3.6` | 最早支持版本：单元测试、Compose 安装与升级 |

6.8.6 镜像在测试中按摘要固定：索引 `sha256:60c3ec0436accf0c7fb8997761f9df63396e8843c81a6540864bc82866ac45fd`，AMD64 `sha256:376d0c93be9a5ba61a44ae3f9dea48a865b58f487169200646295ab6f30a203c`，ARM64 `sha256:c80b8bee1b06a1d417ed036cac8a2f6489f0958444068fd22abf745a5b622758`。摘要由 2026-12-24 拉取的官方镜像得到，已在容器内核对版本号。

从 6.6.6 到 6.8.9，上游的登录会话（`browser-auth.js`）与扩展接口（`extensions.js`）没有变化；变化的是前端按清单拆分加载、登录页的下载入口与会话功能，均不影响本扩展。安装器和在线更新**从不**自动升级 Electerm Web：已有部署继续使用自己的镜像或源码。

## 部署方式与反向代理

| | 源码（systemd） | Docker Compose | `docker run` 独立容器 |
|:---|:---|:---|:---|
| 普通 Linux | 支持 | 支持 | 支持 |
| 宝塔 | 支持 | 支持 | 支持 |
| aaPanel | 支持 | 支持 | 支持 |
| 反向代理 IP 一键修复（控制台与终端） | 支持 | 支持（以 root 管理） | 支持（以 root 管理） |

这些组合在一次性环境中用真实的 systemd、sudo、Nginx 与 Docker 测试，架构为 AMD64 与 ARM64。反向代理修复由真实浏览器在四种组合（源码或 Docker，分别配合发行版 Nginx 或宝塔/aaPanel 目录布局）中走完同一流程：在控制台点击“立即修复”，再完成验证码、登录、WebSocket 终端操作、访客 IP 识别与退出登录；同时使用两个域名，并与另一个独立部署共用同一 Nginx。自动测试中的宝塔和 aaPanel 使用与其相同的目录布局与权限、站点格式、Nginx 构建方式和 init 脚本模拟，不运行面板程序本身。v0.15.1 以及 v0.16.0 的开发版本另外在一次性容器中的**真实 aaPanel 8.0.9** 上，将源码与 Docker 两种部署的完整流程各运行了一次（Debian 12，AMD64，由面板安装的 Nginx 1.26.3；一个站点使用面板的“反向代理”，其余使用“代理项目”）。没有运行中文版宝塔面板本身，也没有在实体 ARM64 设备上测试。要求与限制见[反向代理 IP 一键修复](install.zh-CN.md#反向代理-ip-一键修复)。
