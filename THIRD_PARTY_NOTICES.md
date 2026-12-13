# Third-party notices · 第三方组件声明

Electerm Web CAPTCHA Plus is released under the [MIT License](LICENSE). This
file lists third-party software that the repository contains or that an
installation builds into its output, with the license each is used under.
`python3 tools/check-licenses.py` verifies that every production npm
dependency uses an allowed license; update this file whenever a bundled
component or a direct dependency changes.

本项目以 [MIT 许可证](LICENSE) 发布。下表列出仓库中包含的、或安装时构建进产物的第三方软件及其许可证。

## Upstream project · 上游项目

| Component | License | Notes |
|:---|:---|:---|
| [electerm-web-login-mfa](https://github.com/electerm/electerm-web-login-mfa) | MIT, Copyright (c) since 2017 ZHAO Xudong | This project is a fork; the original copyright notice is kept in [LICENSE](LICENSE). |

## Contained in this repository · 仓库内包含

| Path | Component | Version | License |
|:---|:---|:---|:---|
| `assets/tianai/tac/` (except `frame.html`, `frame.js`) | [Tianai Captcha web SDK](https://github.com/dromara/tianai-captcha) | source commit `8b3dcaf` | Mulan PSL v2, [assets/tianai/LICENSE](assets/tianai/LICENSE) |
| `assets/tianai/tac/images/logo.png`, `services/tianai/branding/logo.png` | Tianai Captcha logo, from the upstream documentation | — | Identifies the Tianai service; the brand belongs to its owner and is not modified |
| `runtime/tianai-service.jar` | [tianai-captcha](https://github.com/dromara/tianai-captcha) | 1.5.6 | Mulan PSL v2, [assets/tianai/LICENSE](assets/tianai/LICENSE) |
| `runtime/tianai-service.jar` | [Gson](https://github.com/google/gson) | 2.13.2 | Apache-2.0, [LICENSES/Apache-2.0.txt](LICENSES/Apache-2.0.txt) |
| `runtime/tianai-service.jar` | [Error Prone annotations](https://github.com/google/error-prone) | 2.41.0 | Apache-2.0, [LICENSES/Apache-2.0.txt](LICENSES/Apache-2.0.txt) |
| `runtime/tianai-service.jar` | [SLF4J API](https://www.slf4j.org/) and SLF4J NOP binding | 1.7.30, 1.7.36 | MIT, [LICENSES/SLF4J-MIT.txt](LICENSES/SLF4J-MIT.txt) |

`runtime/tianai-service.jar` is built from `services/tianai` (original code,
MIT) with the dependencies above shaded in; the build is reproducible and
checked in CI (see [services/tianai/README.md](services/tianai/README.md)).
The SDK frame (`frame.html`, `frame.js`) and the procedurally generated
backgrounds in `services/tianai/src/main/resources/plus-backgrounds/` are
original to this project (MIT).

## Installed and bundled at installation · 安装时安装与打包

Installation runs `npm ci` and builds the login form and console with
esbuild. Of the packages below, altcha, antd, react and react-dom are
bundled into the login form and console (esbuild keeps their legal comments)
and then pruned with the other build-only packages; the others stay
installed in the extension's `node_modules` with their license files. None
of them is stored in this repository. `tools/check-licenses.py` checks the
licenses of both groups and their transitive dependencies in CI.

| Package | Version | License |
|:---|:---|:---|
| altcha, altcha-lib | 3.8.0, 2.10.0 | MIT |
| antd | 6.5.1 | MIT |
| nodemailer | 10.6.3 | MIT-0 |
| otpauth | 9.6.0 | MIT |
| qrcode | 1.5.4 | MIT |
| react, react-dom | 19.2.6 | MIT |
| tencentcloud-sdk-nodejs-captcha | 4.1.347 | Apache-2.0 |
| @napi-rs/canvas (optional) | 0.1.65 | MIT |
| captcha-canvas (optional) | 3.4.0 | Apache-2.0 |
| node-puzzle (optional) | 2.0.2 | MIT |
| skia-canvas (optional) | 4.0.2 | MIT |

Transitive production dependencies use MIT, ISC, Apache-2.0, MIT-0, 0BSD or
BSD-2-Clause, as recorded in `package-lock.json`. Commercial CAPTCHA SDKs
(Tencent Cloud, GeeTest, Cloudflare Turnstile, hCaptcha, Google reCAPTCHA)
are loaded from the vendors at runtime and are not distributed by this
project.
