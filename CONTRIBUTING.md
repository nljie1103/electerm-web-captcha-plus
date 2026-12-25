# 参与贡献 · Contributing

**简体中文** · [English](#english)

感谢你愿意改进 Electerm Web CAPTCHA Plus。本项目是官方 Electerm Web 的独立登录安全扩展，任何改动都不得削弱现有的安全边界。完整的工程、测试与发布规范见 [AGENTS.md](AGENTS.md)，本文只是入门摘要。

## 开始之前

- 安全漏洞请按 [SECURITY.md](SECURITY.md) 私密报告，不要提交公开的复现代码。
- 较大的改动请先说明动机与方案。保持官方扩展接口（`login`、`settings`、`appExtend`），不修改宿主认证代码；宿主缺少的能力应向[上游](https://github.com/electerm/electerm-web)提议，参见 [docs/host-extension-api.md](docs/host-extension-api.md)。
- 阅读 [架构说明](docs/architecture.zh-CN.md)，了解模块边界与特权模型。

## 开发环境

需要 Node.js 24+、npm、Python 3.11+（安装器本身兼容服务器上的 Python 3.8+）；浏览器测试另需 Chromium 与 OpenSSL，天爱运行测试需要 Java 21+，集成测试需要可运行特权容器的 Docker。

```bash
npm ci --include=dev
npm run build
npm ci --prefix tools/lint && npm run lint      # ESLint；`npm run lint -- --fix` 自动整理格式
npm ci --prefix tools/test                      # 仅测试使用的依赖（Playwright、SMTP 测试服务器）
ruff check . && ruff format --check .           # Ruff 0.17.7（或使用 AGENTS.md 中的固定镜像）
npm test                     # 需要 ELECTERM_WEB_DIR 指向已构建的兼容宿主
npm run test:installer
npm run test:browser
npm run test:runtime
tools/ci/integration/run.sh all   # 一次性容器中的真实 systemd/sudo/Nginx/Docker
```

宿主基线与准备方式见 `tools/ci/prepare-host.sh`。不要在自己的服务器上直接运行 systemd、sudoers、Nginx 或 Docker 相关的破坏性测试，只在一次性容器或 CI 中运行。

## 代码要求

- 每个修复与功能都配回归测试，尽可能先写会失败的测试。
- 提交前通过 ESLint（`npm run lint`）、Ruff 与 ShellCheck；不要为了通过检查而放宽断言或规则。纯格式调整单独提交，不与功能改动混在一起。
- 配置字段只在 `settings/schema.js` 中声明，校验规则在 `settings/validation.js`；新增字段时同步更新 `.env.example` 与文档（参见架构说明中的“配置字段”）。
- 改动 `scripts/proxy-root.py` 或 `scripts/proxy_config.py` 会改变主机上以 root 运行的代码，必须遵守 AGENTS.md 中“特权代码”一节，包括记录已发布修复器的摘要和协议版本规则。
- 说明文档以简体中文为主，`README_en.md` 等英文文档须保持完整对应。代码注释、内部技术文档与测试说明使用英文；标识符、命令与路径保持原样（见 AGENTS.md 的 “Language”）。
- 不提交 `node_modules`、`.env`、密钥、数据库、备份或构建产物。
- 不写入任何真实部署的信息：示例、测试与文档只用占位符（`<project>`、`/path/to/electerm-web`）、保留域名（`example.com`、`.example`、`.test`）与文档地址段（`192.0.2.0/24`、`198.51.100.0/24`、`203.0.113.0/24`）。`python3 tools/check-privacy.py` 检查文件与提交历史，“Privacy scan”是必需检查。

## 提交与发布

日常开发在 `dev/vX.Y.Z` 分支进行；每个版本在 `main` 上只有一个提交，标题为 `vX.Y.Z 中文变更摘要`（版本号必须在最前，例如 `v0.13.0 更新仓库结构与代码清理`；摘要可以用“更新”“修复”开头，但版本号绝不放在末尾），正文为简短中文并包含 `完整说明见 .github/releases/vX.Y.Z.md。`；发布说明与 GitHub Release 的标题和正文使用简体中文；所有者要求双语时，在末尾的 `## English` 下附上完整的英文版本。只有通过全部必需检查的提交才会发布，规则以 AGENTS.md 为准。外部贡献的拉取请求会在合入版本时被压缩，并在提交说明中保留作者署名。

<a id="english"></a>

## Before you start

- Report security vulnerabilities privately as described in [SECURITY.md](SECURITY.md); never open a public reproduction.
- Discuss larger changes first. Keep the official extension contracts (`login`, `settings`, `appExtend`) and never patch host authentication; propose missing host capabilities [upstream](https://github.com/electerm/electerm-web) (see [docs/host-extension-api.md](docs/host-extension-api.md)).
- Read the [architecture overview](docs/architecture.md) for module boundaries and the privilege model.

## Development setup

You need Node.js 24+, npm and Python 3.11+ (the installer itself supports the server's Python 3.8+); the browser tests also need Chromium and OpenSSL, the Tianai runtime test Java 21+, and the integration tests Docker with privileged containers. The commands are the same as in the Chinese section above; lint tooling installs separately with `npm ci --prefix tools/lint` and the test-only packages (Playwright, the SMTP test server) with `npm ci --prefix tools/test`, so host installations never download either. Run destructive systemd, sudoers, Nginx or Docker tests only in the disposable integration containers or in CI, never on a server you care about.

## Code requirements

- Every fix and feature comes with a regression test, written to fail first where practical.
- ESLint (`npm run lint`), Ruff and ShellCheck must pass; never relax an assertion or a rule to make a check pass. Commit pure formatting separately from functional changes.
- Settings fields are declared only in `settings/schema.js`, with server rules in `settings/validation.js`; document every new field in `.env.example` and the guides (see "Settings fields" in the architecture overview).
- Changing `scripts/proxy-root.py` or `scripts/proxy_config.py` changes code that runs as root on hosts: follow "Privileged code" in AGENTS.md, including the released-helper digests and protocol rules.
- Documentation is Simplified Chinese first, with complete English equivalents. Code comments, internal technical documents and test notes are English; identifiers, commands and paths stay unchanged (see "Language" in AGENTS.md).
- Never commit `node_modules`, `.env`, keys, databases, backups or build outputs.
- Never include details of a real deployment: examples, tests and documents use placeholders (`<project>`, `/path/to/electerm-web`), reserved domains (`example.com`, `.example`, `.test`) and documentation address ranges (`192.0.2.0/24`, `198.51.100.0/24`, `203.0.113.0/24`). `python3 tools/check-privacy.py` checks the files and the commit history; "Privacy scan" is a required check.

## Commits and releases

Development happens on `dev/vX.Y.Z` branches. Each version is exactly one commit on `main`, titled `vX.Y.Z 中文变更摘要` (the version always first, for example `v0.13.0 更新仓库结构与代码清理`; the summary may start with 更新 or 修复, but the version is never at the end) with a short Chinese body containing `完整说明见 .github/releases/vX.Y.Z.md。`; release notes and GitHub Release titles and descriptions are Simplified Chinese; when the owner asks for bilingual notes, a complete English version follows at the end under `## English`. Only commits that passed every required check are released; AGENTS.md is authoritative. Pull requests from contributors are squashed into the version commit with their authorship credited in the commit message.
