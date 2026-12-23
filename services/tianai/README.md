> The embedded Tianai provider runs on the bundled Java 21 runtime that the installer's `--tianai` option (or `npm run setup`) downloads and verifies; a system Java is used only with `TIANAI_ALLOW_SYSTEM_JAVA=1`. The checksum-verified bundled JAR starts on demand, on loopback with an ephemeral port, sleeps when idle and exits with its parent. It is not supported inside directory trees that BaoTa resets permissions on; see [where CAPTCHA Plus and Tianai are supported](../../docs/compatibility.md). External service instructions are optional.

> 内置天爱使用安装器 `--tianai` 选项（或 `npm run setup`）下载并校验的内置 Java 21 运行时；仅在设置 `TIANAI_ALLOW_SYSTEM_JAVA=1` 时使用系统 Java。内置服务无需独立容器，按需启动、空闲休眠。在宝塔会重置权限的目录树内不受支持，详见[支持范围](../../docs/compatibility.zh-CN.md)。以下外部服务配置仅用于兼容旧部署。

# 天爱验证码（官方 Java 1.5.6）

本项目通过 Maven 固定依赖 `cloud.tianai.captcha:tianai-captcha:1.5.6`，
保留官方生成、轨迹验证实现；Electerm Web CAPTCHA Plus 仅增加内部 HTTP 桥接、一次性挑战和登录绑定。
前端使用官方 SDK 同版本源码构建，存放在 `assets/tianai/tac`，不从 CDN 加载。
上游源代码：[dromara/tianai-captcha](https://github.com/dromara/tianai-captcha)，
固定源码提交 `8b3dcafda7e8333b5692ec720799c534d40226eb`。
SDK 保留原木兰宽松许可证 MulanPSL-2.0；本项目原 MIT 不变。

## 主机启动（Java 21 / Maven 3.9+）

在仓库根目录运行 `mvn -f services/tianai/pom.xml -B package`。
为 Java 服务和 Electerm Web CAPTCHA Plus 进程设置相同的随机 `TIANAI_TOKEN`
（例如本机执行 `openssl rand -hex 32` 生成，不要提交或分享）。
Java 进程默认监听 127.0.0.1:8081：

```sh
java -Djava.awt.headless=true -jar services/tianai/target/tianai-service-1.0.0.jar
```

在 Electerm 的启动环境中设置 `ENABLE_AUTH=1`、已有的安全 `SERVER_PASS`、
`TIANAI_URL=http://127.0.0.1:8081`、相同的 `TIANAI_TOKEN`。
通过宿主环境变量 `CAPTCHA_TYPE=tianai` 启动；修改配置后重启宿主，先在隔离环境验收。
`TIANAI_TYPE` 默认 SLIDER，可选 ROTATE、CONCAT、WORD_IMAGE_CLICK、POW。
POW 是工作量证明而不是图形行为验证；不默认启用。

Java 地址和共享密钥为主机专用启动配置，不提供浏览器编辑接口。
禁止将 Java 服务直接发布到公网；同机部署默认回环地址，容器部署仅允许私有网络。
服务故障、过期、失败或重复挑战均拒绝登录；无自动降级。
启用前应保留主机恢复访问方式并实测登录。

## 内置 JAR 的可复现构建

`runtime/tianai-service.jar` 由本目录源码构建，运行前按 `runtime/SHA256SUMS` 校验。
`pom.xml` 固定全部插件版本与 `project.build.outputTimestamp`，
`build-jar.sh` 在按摘要固定的 Maven 3.9 / Temurin 21 镜像中构建（需要 Docker），并由 Maven 校验依赖校验和：

```sh
services/tianai/build-jar.sh --check   # 重新构建并确认与已提交的摘要完全一致
services/tianai/build-jar.sh           # 修改源码或依赖后：替换 JAR 与 SHA256SUMS
```

CI 在 AMD64 与 ARM64 上执行 `--check`，确保已提交的 JAR 可由公开源码逐字节复现。

## 前端 SDK 构建

`sh services/tianai/build-sdk.sh /绝对路径/到/仓库/assets/tianai`
在临时目录拉取固定提交，执行 npm ci 和官方 buildprod，
将官方 `dist/tac` 与 SDK LICENSE 复制至指定**空目录**。
更新 SDK 前需要重新验证全部验证码类型与授权流程，核实许可。
现有 vendored SDK 由该固定提交构建；SHA256：
- js/tac.min.js: 9c8b2887f33020ba61eaf1f0d71cef76153ea862b378ab60e3ae2aed1ee325fc
- css/tac.css: daf8f79f8f04d09f24afd24a556e169b0dbdd1b84d560273d8f54ec50f66beeb
- images/dun.jpeg: d9178a8c4cca36e3df6c3acd7e895ce9d34dd60ef3f1cf4a70c94d4324ed96e7

官方 SDK 在不带 same-origin 权限的 iframe 中运行，生成结果由 Electerm 传入，
轨迹由 iframe 返回，最终登录由后端向 Java 服务验证；浏览器回调不代表通过校验。


## Docker 私有服务

在仓库根目录运行：

```sh
docker build -t electerm-plus-tianai:1.0.1 services/tianai
docker network create --internal electerm-plus-internal
umask 077
printf 'TIANAI_TOKEN=%s\n' "$(openssl rand -hex 32)" > tianai.env
docker run -d --name tianai --network electerm-plus-internal --restart unless-stopped --memory 512m --cap-drop ALL --security-opt no-new-privileges --env-file tianai.env electerm-plus-tianai:1.0.1
```

Electerm 容器需要同时连接原网络和 electerm-plus-internal，并在创建时使用同一 env 文件以及 `TIANAI_URL=http://tianai:8081`。不要覆盖已有 env 或共享密钥。Java 服务不要使用 -p 发布端口。先在独立测试中确认服务可生成挑战，再启用天爱。若 Java 服务未部署，挑战生成失败，登录不会降级放行。


## 本地图片与品牌标志

图形验证码（SLIDER、ROTATE、CONCAT、WORD_IMAGE_CLICK）使用17张本地背景：
官方依赖自带的 `1.jpg` 加上16张原创程序化插画。资源由 `TACBuilder.addResource`
注册，仍由官方库随机选图和生成挑战，随机抽取允许偶尔重复。POW 不需要图片。
插画源文件位于 `src/main/resources/plus-backgrounds`；如需重建，在仓库根目录运行
`node services/tianai/generate-backgrounds.mjs`（需要项目依赖）。不请求外部图床。

品牌标志来自固定版本上游文档中列出的官方图片地址：
https://minio.tianai.cloud/public/static/captcha/images/logo.png
（30×30 PNG，SHA256：5965f15d408742271464c9b3233ecdf8930427a320c0e61e7bf40df72130e9b0）。
保留本地副本用于标识天爱服务，不修改品牌所有权；SDK 构建脚本会同步复制它，
浏览器等待入口和实际挑战均使用本地图片，不请求第三方域名。
