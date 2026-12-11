# Archived tools · 归档工具

These files are kept only as a record of how the project was first derived
from [Electerm Web Plus](https://github.com/nljie1103/electerm-web-plus).
They are not part of the build, tests or releases, and each one exits
immediately if run.

本目录仅保存项目最初从 Electerm Web Plus 派生时使用的工具，用于追溯来源。它们不参与构建、测试或发布，运行时会立即退出。

| Path | Former role |
|:---|:---|
| `plus-sync/sync-plus-ui.py` | Generated `ui/` login components and `settings/` modules from the pinned Plus commit `99667c8`. |
| `plus-sync/sync-plus-styles.cjs` | Compiled the Stylus sources into `ui/login.css` and `settings/native.css`. |
| `plus-sync/check-plus-sync.py` | Verified that generated files still matched the Plus baseline. |
| `plus-sync/styles/*.styl` | The Stylus sources those tools compiled. |

Since v0.5.1 the runtime sources in this repository (`ui/`, `settings/`,
`captcha/`, including `ui/login.css` and `settings/native.css`) are
maintained directly in this repository and are authoritative. Never regenerate them from Plus or
from these files: doing so would silently revert security and interface
fixes. Change the runtime sources instead, with tests.

自 v0.5.1 起，本仓库的运行源码（`ui/`、`settings/`、`captcha/`，包括 `ui/login.css` 与 `settings/native.css`）直接维护，是唯一权威来源。不要再从 Plus 或这些文件重新生成，否则会悄悄撤销安全与界面修复。
