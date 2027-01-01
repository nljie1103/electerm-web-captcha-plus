# Engineering and release standards

These rules are permanent for this repository. Every development session,
human or automated, follows them. `CLAUDE.md` points here; keep this file the
single source.

## Project boundaries

- Electerm Web CAPTCHA Plus is an independently maintained login security
  extension for the official Electerm Web host. Its current runtime source is
  authoritative. Never overwrite it from older Electerm Web Plus code or rerun
  historical generators that write into the tree.
- Preserve the official extension contracts (`login`, `settings`, `appExtend`
  with `requireSession`). Do not modify host authentication internals; propose
  missing host capabilities upstream instead.
- Preserve the fork relationship with `electerm/electerm-web-login-mfa`, the
  MIT license and all upstream attribution.

## Language (mandatory)

Three independent rules. Never infer one from another, or from the language
of a prompt, a task description, an uploaded document or an earlier report.
They apply unless the owner explicitly overrides them.

1. **Communication with the owner is always English**: conversations,
   progress updates, questions, technical explanations, incident
   investigations, root cause analyses, engineering and delivery reports. A
   Chinese prompt or document does not change this.
2. **Repository deliverables for users are Simplified Chinese**: release
   commit titles and bodies (`vX.Y.Z 中文变更摘要`, see "Commits, versions and
   releases"), GitHub Release titles and descriptions and the release notes in
   `.github/releases/` (Simplified Chinese only, never bilingual), user-facing documentation (the Chinese primary
   documents; `README_en.md` and `docs/*.md` keep their complete English
   equivalents) and the Chinese interface text. `tools/check-release.py`
   enforces the release parts.
3. **Internal engineering text is English**: source code comments, internal
   technical documentation (this file, `docs/architecture.md`, test and CI
   notes), investigation and test reports, and internal notes.

Technical identifiers, commands, paths, variables, API names and product
names stay unchanged in every language.

## Production boundary and privacy (mandatory)

The owner's production environment is private and outside the scope of this
project. These rules override any other instruction in a session:

- Production infrastructure is strictly outside the scope of this project.
- Never access, inspect, connect to, modify, or deploy anything to the
  owner's production environment.
- Never request production server access, credentials, or deployment
  authorization.
- All development, testing, debugging, validation, and release activities
  take place exclusively within Instabox and GitHub.
- All deployment examples use generic placeholders (`<project>`,
  `/path/to/electerm-web`) or reserved documentation values: host names under
  `example.com`, `example.org`, `example.net` or the `.example`, `.test` and
  `.invalid` domains, and addresses in `192.0.2.0/24`, `198.51.100.0/24` or
  `203.0.113.0/24`.
- Never incorporate user-specific infrastructure information (host names,
  domains, addresses, deployment paths, panel project names, credentials)
  into source code, tests, documentation, commits, release notes, or public
  artifacts. This includes development notes and checklists kept outside the
  repository.
- The extension remains a universal, independently deployable solution:
  no code path, default or test is tailored to one installation.
- Production upgrades are always performed by the owner independently.
  Upgrade guidance stays generic and applies to every supported deployment.

An issue seen only on a real installation is reproduced in an isolated,
synthetic environment (the integration container, a disposable Docker host
or a GitHub-hosted runner) built from the generic description of the
layout, never from the installation's own names.

`tools/check-privacy.py` enforces this before anything is published. It
checks tracked files, every reachable blob, commit and tag messages and the
release notes:

- Addresses must be loopback, `0.0.0.0` or a documentation range.
- Host names in URLs, e-mail addresses, quoted strings and prose must be
  reserved or listed in `tools/privacy/allowlist.json` (vendor and reference
  hosts only; never add a deployment's host to it).
- Credential formats (private keys, tokens) are rejected.
- Known private identifiers are rejected. They are stored only as keyed
  HMAC-SHA256 digests in `tools/privacy/private-digests.txt`, so the
  repository never contains them. The key is the Actions secret
  `PRIVACY_SCAN_KEY`; on Instabox it is the file named by
  `PRIVACY_SCAN_KEY_FILE` (see `env.sh`), outside the repository. The
  file's `key-check` line (`--key-check`) proves the key made the digests;
  the scan refuses to run with any other key.
- Findings name the file, line and rule, never the matched value.

The scan has two layers. `--public` applies the generic rules and never
reads a key; it is the required "Privacy scan" job and runs for every pull
request, including forks. The maintainer layer (`--require-private`) checks
the registered digests with the secret; it is the required "Privacy scan
(maintainer)" job and runs only for pushes and for pull requests whose head
is this repository. Never add `pull_request_target`, `workflow_run` or any
other trigger that would run untrusted code with secrets, and never pass the
secret to another job (`test/test_privacy_scan.py` checks the workflows).

The maintainer job is a required check, and the release workflow scans
the tag's tree, history, messages and notes with `--require-private` before
it creates a release. To register a further identifier, pipe it into
`python3 tools/check-privacy.py --add-private` on Instabox and append the
printed digest; never type the identifier into a commit, issue, test or
report. Tests of the scanner use synthetic values assembled at run time.

## Environment and identity

- Development environment: the owner's Instabox machine, workspace
  `/data/home/captcha-plus-dev` (`repo/`, `hosts/`, `tools/`). Run
  `. /data/home/captcha-plus-dev/env.sh` for Node 24 and the host paths.
- GitHub operations use the authenticated GitHub CLI as `nljie1103`. Before
  pushing, verify `gh auth status` and `gh api user --jq .login`. Never switch
  accounts, replace the authentication, or use a weaker connector for work
  the CLI can do.
- Git identity, set in this repository's config only:
  `Jiu Liu <59471244+nljie1103@users.noreply.github.com>`.
- Do not touch unrelated projects, services or files on the machine.
- System-level and destructive tests (systemd units, sudoers, Nginx, Docker
  deployments) run only in disposable environments: the integration
  container (`tools/ci/integration/run.sh`) or GitHub-hosted runners. Never
  run them directly on the development machine. Production hosts are out of
  scope entirely (see above).

### Managing the Instabox machine

Manage the machine without waiting for the owner, within the platform's
limits:

- Before work, verify the account (`whoami`) and the machine, and read its
  actual configuration and state: `state`, `runtime.ready`,
  `maxRunMinutes`, `runStartedAt`, `autoSuspendAfterSeconds`,
  `cooldownUntil`. Never assume a run limit; it has changed between 120 and
  480 minutes. Work out the remaining run time from `runStartedAt`.
- Resume a suspended machine and start a stopped one; after a resume, check
  that background jobs survived (`processesPreserved`) and re-check
  `gh api user --jq .login`.
- Run anything longer than a few seconds as a background job with a
  persistent log under the workspace `logs/`, and make long jobs resumable.
  Keep each MCP call short, with a timeout below three minutes, and look at
  the log again instead of holding one call open.
- Do not restart the machine or its jobs without a reason; preserve the
  workspace and the GitHub CLI authentication.
- Respect platform limits and cooldowns; never work around them. When the
  machine cannot be used (cooldown, quota, platform error), follow "Working
  without supervision" below, and continue with work that does not need it.
- An MCP timeout or error is not evidence that the machine failed: check its
  state and the job logs before retrying, and never repeat a step that may
  already have happened (a push, a tag) without verifying first.

## Working without supervision (mandatory)

The owner's permanent rules of 2026-12-25 for every development task and
release. They are not recommendations.

### Every reported item gets its own answer

Applies to every bug, feature request, question, improvement and security
concern the owner submits, however many there are.

- Track every item individually from the moment it is submitted, including
  items added later in the same task and relevant defects found while working.
  Keep the owner's numbering and wording where possible. Never reduce the
  number of items, merge unrelated ones or leave one out.
- Every substantive development response, requested status update and final
  delivery says for each item: what was requested, what was actually modified,
  what is fixed, implemented or improved, what was verified and how, what still
  needs adjustment or real-world verification, what is unresolved, and why.
- It contains a concise table, one row per item:

  | No. | Original Issue or Requirement | Actual Modification or Improvement | Current Status | Remaining Work or Verification |
  | --- | --- | --- | --- | --- |

  The status is exactly one of: FIXED AND VERIFIED; IMPLEMENTED — AUTOMATED
  TESTS PASSED; IMPLEMENTED — REAL-WORLD VERIFICATION PENDING; IMPROVED;
  PARTIALLY FIXED; NOT FIXED; NOT REPRODUCED; BLOCKED; NOT TESTED; IN PROGRESS.
- It ends with accurate totals: items submitted, completed, partially
  completed, unresolved and awaiting verification. Every item counts once.
- "All bugs have been fixed", "all tests passed", "development is complete",
  "the improvements have been implemented" or "the release has been published"
  is never an answer by itself, and passing tests, however many, do not replace
  answering an item. Describe the modification, not that it was completed.
- A widget that loads or a simulated test is never reported as a successful
  commercial CAPTCHA verification, and external SMTP connectivity or real mail
  delivery is never claimed without having been tested.
- This does not call for unsolicited progress reports, repeated summaries or
  separate documents.

### Tests: what is needed, once, without waiting for them

- Tell apart: local tests of the change itself; targeted regression tests of
  modified code; earlier results that are still valid; GitHub CI; CodeQL and
  security scans; release verification and publication; and real-world
  verification that needs a person.
- When executable code changes, test the affected behavior and its security
  boundaries. After fixing a defect, run its targeted regression tests. Never
  repeat a complete suite without a technical reason. Documentation, release
  notes, translations and this file need no further integration run unless they
  change executable behavior or a mandatory release check.
- Reuse an earlier result only while it still applies, and name the commit it
  belongs to. Never present the result of an older commit as verification of
  behavior changed since.
- Never spend a session waiting for automated tests, on Instabox or on GitHub:
  no long sleeps, no blocking polling scripts, no repeated MCP or Actions status
  checks, no extended run time and no monitoring of background tests. Long local
  tests go to an independent background service, everything else to GitHub.
- The waiting is not moved to an earlier stage either. The required checks run
  after the task has ended; the release workflow waits for them and enforces
  them. When a tool makes a session wait, change the tool.
- A failed required check stops the publication and is never bypassed. The aim
  is less repetition and waiting, not less quality or security.

### Publishing is GitHub's job

- The whole publishing process runs in GitHub Actions and never depends on
  Instabox staying online. GitHub Actions alone verifies the release, prepares
  its contents, verifies the signatures and publishes the Release.
- The normal order: investigate the reported items; implement them; run the
  necessary local and targeted regression tests; review security and
  compatibility; create and push the final signed commit; start the official
  release automation (`tools/start-release.sh`); answer every item; end the
  task.
- Once development, tests, signed commits, the signed tag and the pushes are
  complete, the release workflow has been triggered: finish the task at once.
  Do not poll GitHub Actions or wait for the publication.
- A background service started on Instabox is not the release workflow. When
  something prevents the workflow from being triggered, report exactly that
  pending state.
- **The task ends when the release workflow has been triggered.** Once the
  implementation, the required pre-release tests, the security review, the
  signed commits and the pushes are done and the official release workflow was
  triggered successfully, development is complete: give the final report
  immediately and end the task. Completion does not include the end of the
  workflow, CI, CodeQL, artifacts, the automated release verification or the
  publication of the Release; GitHub Actions finishes these on its own.
- No long sleeps, no continuous polling, no conversation kept open and no
  Instabox kept online to watch GitHub Actions after that point.
- A triggered workflow is not a finished workflow, and neither is a published
  Release: report the status that is actually known. This boundary never
  allows skipping a required pre-release test or a publication safeguard, and
  a statement known to be wrong is corrected before the tag is pushed.
- No background script on Instabox waits for GitHub Actions to publish a
  Release afterwards. A suspended or stopped machine, a lost MCP connection or
  an ended conversation must not keep a triggered release from being published.
- Every signing requirement, security check and integrity guarantee stays.
  Never bypass a failed check and never expose a private signing key.

### MCP failures and timeouts

- Every MCP call, remote command and external request has a reasonable, bounded
  timeout wherever that is technically possible. Where a tool cannot enforce
  one, use another bounded way (`timeout`, a background job with a log).
- When an MCP server is offline, disconnected, unresponsive, or answers with a
  timeout or a temporary connection error, recover and retry automatically: at
  most two retries after the first failure, with a short delay between them.
- Before retrying anything that changes files, commits, releases or system
  state, verify whether the previous attempt succeeded.
- When the connection is still unavailable after those retries, stop the
  affected operation at once and notify the owner. Never stay blocked silently
  for hours.
- Never wait indefinitely for an MCP server, machine, command or service, and
  never repeat a failing command without a recovery strategy.
- Long-running commands use bounded execution, a background process or a limited
  number of status checks.

### Reporting when the owner is needed

When automatic recovery fails, report immediately:

1. which MCP server or remote machine is unavailable;
2. which command or operation failed;
3. the actual error message;
4. how many recovery attempts were made;
5. the current development progress;
6. whether changes have been saved, committed or pushed;
7. exactly what the owner must do to restore access.

Do not go on waiting silently, and do not present development as progressing
while a required tool is unavailable.

### Recovery and continuity

- Preserve all completed work, including valid uncommitted changes. Never
  discard, overwrite or needlessly recreate it.
- Once access is back, inspect the actual state of the repository and the
  environment first, then resume at the point of interruption instead of
  starting the task again.
- Continue alone whenever a problem can be solved safely without the owner.
  Interrupt the owner only for a genuine blocker that needs the owner's action.

### Communication and completion

- No unnecessary intermediate reports and no repeated requests for
  confirmation. Development, tests, commits, pushes and triggering the release
  workflow are completed autonomously.
- A genuine blocker is the explicit exception: report it immediately. Never
  leave a session silently blocked.
- The final report has the answer to every reported item with its table and
  totals, the implementation results, the test results, the remaining
  limitations, the commit URL, the Release URL and the release workflow URL.

## Code style and structure

- JavaScript follows `tools/lint/eslint.config.js` (ESLint with @stylistic:
  2-space indent, single quotes, no semicolons); Python follows `ruff.toml`
  (Ruff lint and format, Python 3.8 compatible). CI fails on any finding.
  Lint tooling (`tools/lint/`) and test-only packages (`tools/test/`) have
  their own lockfiles so host installations never download them; the root
  `package.json` lists only what hosts need to run and build the extension.
- Fix findings at the cause. Never disable a rule for a whole file to make
  it pass, except where `ruff.toml` documents why (the root helper keeps its
  layout until its next deliberate change).
- Mechanical reformatting is a separate commit on the development branch,
  never mixed with functional edits, and must be shown not to alter behavior
  (identical minified output for JavaScript, identical AST for Python).
- `docs/architecture.md` describes the module boundaries; update it with any
  change to them. The historical Electerm Web Plus synchronization tools
  were removed in v0.13.0 (they exited at once and were never run); they
  remain in Git history before that release.
- Anything relied on in Electerm Web beyond the extension contract (the
  session cookie, the files that identify a host) is declared only in
  `host-compat.js` and `scripts/manager/host_compat.py`, and
  `test/host-compat.test.js` checks it against every pinned host.
- Host-side Python packages (`scripts/manager/`, `scripts/proxy_repair/`)
  import modules, not their names (`common.run(...)`,
  `proxy_config.root_owned(...)`), so a test patches one place for every
  caller. Entry scripts keep their paths and command lines (`install.sh`,
  `scripts/install.py`, `scripts/quick_install.py`, `scripts/update-agent.py`,
  `scripts/tui.py`, `scripts/docker_agent.py` and the root helper files). Names that a running update agent of an
  earlier release imports lazily from the files an online update installed
  keep working (`scripts/proxy_web.py`), because such an agent runs until it
  restarts itself.

## Commits, versions and releases

- Semantic versioning. One completed version is exactly one commit on
  `main`, whose parent is the previous version's commit. Its message, in
  Simplified Chinese:
  - Subject `vX.Y.Z 中文变更摘要`: the version first with nothing before it,
    one space, then a concise and accurate Chinese summary of the release,
    for example `v0.11.0 天爱环境评估与运行时安全加固`,
    `v0.13.0 更新仓库结构与代码清理` or `v0.13.0 修复安全漏洞与逻辑缺陷`. The
    summary may itself start with `更新` or `修复`. Never put the version at
    the end (the form `更新 xxx vX.Y.Z` or `修复 xxx vX.Y.Z` is not allowed for
    any new commit), nothing before the version, no English prefix such as
    `Fix` or `Release`, no English title, no generic subject. This
    version-first format is mandatory for every future commit (owner's rule,
    2026-12-23).
  - Body: a blank line, then a short Chinese body (at most eight lines)
    containing the line `完整说明见 .github/releases/vX.Y.Z.md。`; the details
    belong in the release notes.
  - No AI credits and no `Co-authored-by` trailers; a contributor's squashed
    pull request is credited by name in the body.
  `tools/check-release.py` rejects any other form, a second commit for the
  version, and any other commit on `main` naming the version. Work happens
  on `dev/*` branches and is squashed; temporary, experimental and
  corrective commits never reach `main`.
- Historical exception, kept as published: the v0.10.0 commit uses the
  subject form `更新 <摘要> v0.10.0`. `HISTORICAL_SUBJECTS` in
  `tools/check-release.py` accepts exactly that published subject and
  nothing else.
- History correction of v0.11.0 (2026-12-23, explicitly authorized by the
  owner, a one-time exception to "never rewrite history or move tags"): the
  release commit `2737da7` was replaced by `aaf5db4`, with the same parent,
  the subject `v0.11.0 天爱环境评估、运行时完整性校验与宿主代理加固`, a Chinese
  body, the Chinese notes, and the subject rule of this file in its release
  checker so its own release gate passes; no implementation file changed.
  `main` and the re-signed annotated tag were pushed together while the two
  rulesets were briefly disabled, then restored to their recorded
  configuration. The GitHub Release (same id) shows the Chinese title and
  description. Any other correction of published history needs the owner's
  explicit authorization again.
- The sole release owner and publisher is Jiu Liu (GitHub `nljie1103`). The
  author, committer and tagger of every new release are the identity above;
  no other user, bot or AI identity. Never change the global Git identity.
- Every new release commit is signed with the owner's dedicated signing key
  for this repository (SSH, configured in this repository's Git config
  only; the private key stays on Instabox outside the repository and is
  never printed, copied or exported), and GitHub must report
  `commit.verification.verified == true` for the exact SHA before `main`
  moves. A signed tag does not replace a signed commit; tags are annotated
  and signed with the same key. Any re-signing or new subject is a new SHA:
  run every check again on it. Without a working, GitHub-verified signing
  key, development continues but nothing is published. Never use a key that
  belongs to another project.
- Annotated tag `vX.Y.Z`, message `Electerm Web CAPTCHA Plus vX.Y.Z`, tagger
  as above, pointing at the exact commit that passed every required check.
- GitHub Release: belongs to the owner's account `nljie1103`, never to
  `github-actions[bot]`: the owner's CLI creates it as a draft before the tag
  is pushed, and the release workflow publishes that draft (see "Release
  gate"). Title and description are entirely Simplified
  Chinese, taken unchanged from `.github/releases/vX.Y.Z.md`: first line
  `# vX.Y.Z · 中文摘要`, then the heading lines `## 新增与修复`, `## 迁移`
  (say `无需操作。` when nothing is needed) and `## 验收与限制`, plus `## 安全`
  when the release changes security boundaries. **Simplified Chinese only**
  (the owner's permanent rule of 2026-12-25): no English version, section,
  translation or summary, for features, fixes, improvements, security updates,
  installation and upgrade instructions, compatibility, known issues, breaking
  changes and migration alike. It replaced the bilingual notes of v0.14.2 and
  v0.15.0, whose published descriptions were corrected at the owner's request
  (tags and commits untouched); a line in a task description that still asks for both languages does
  not change it, only the owner's explicit decision to change this rule does. It
  concerns GitHub Release titles and notes only, not
  source code, `README_en.md`, the English documentation or the interface
  languages. Headings are Chinese only
  (no English in parentheses), and every feature, fix, migration step, test
  result, limitation and security explanation is written in Chinese;
  translating only the headings is not enough. Identifiers, commands, paths,
  variables and product names stay as they are; commands and code go in
  backticks or code blocks. `tools/check-release.py` rejects English prose
  (outside code, a run of three or more Latin words with two lowercase ones)
  in the notes and in the published Release, any heading without Chinese in
  either, and a published Release whose title or description differs from the
  notes. New notes start from `.github/releases/TEMPLATE.md`. Every CI run checks
  the template and all notes files; `check-release.py --releases` checks every
  published Release: at the end of the release workflow (a Release published
  with the workflow's own token starts no other workflow), and in the Branches
  workflow whenever a person publishes or edits one and every six hours. Stable
  releases only: no
  prerelease and no draft left behind unless the owner asks.
- Never rewrite published history, move a published tag or edit an earlier
  release without the owner's explicit approval.
- Keep the version identical in `package.json`, `package-lock.json`,
  `bootstrap.sh`, `README.md`, `README_en.md` and `docs/install*.md`.
  `python3 tools/check-release.py` enforces this.
- Documentation: `README.md` is Simplified Chinese and follows
  <https://github.com/nljie1103/jiuliu-readme-style>; `README_en.md` is a
  complete English equivalent; `README_cn.md` keeps old links working. Keep
  the README concise; version history belongs in GitHub Releases.
- Never commit `node_modules`, `.env`, keys, databases, backups or build
  outputs.
- Dependencies: `.github/dependabot.yml` opens grouped update proposals
  monthly. They are never merged as they are and never auto-merged: an
  accepted update goes into the next version's commit, pins stay exact (npm
  versions, action SHAs, image digests), and every required check runs as
  for any change. Packages that only build the bundles (esbuild, react,
  react-dom, antd, altcha) are devDependencies and are pruned on hosts after
  the build; `tools/check-licenses.py` still checks the bundled ones.

## Branches

- `main` is the only permanent branch. `dev/vX.Y.Z` (development) and
  `release/vX.Y.Z` (the squashed release commit, for CI and release
  validation) are temporary and exist only while that version is in
  progress.
- After a stable release has been published and verified, that version's
  temporary branches are deleted:
  1. Confirm nothing necessary is missing: each branch's tree equals the
     tagged release (`git diff --quiet origin/<branch> vX.Y.Z`), or every
     difference is already on a newer development branch. Never delete a
     branch whose unique changes have not been carried forward.
  2. Delete `dev/vX.Y.Z` and `release/vX.Y.Z` (and any `-rN` candidate
     branches of that version) on GitHub.
  3. Confirm `python3 tools/check-release.py --branches` passes: GitHub
     lists only `main` and the branches of versions newer than the latest
     published release. The Branches workflow (`.github/workflows/branches.yml`)
     runs the same check after every branch deletion by a person and every six
     hours, and the release workflow after its own deletions, so a branch left
     behind fails visibly.
- The release workflow does this by itself after a successful, verified
  publication (`tools/clean-release-branches.sh`); a branch that still differs
  is kept and reported, never deleted blindly. Local copies of the branches
  are deleted at the start of the next task (`git fetch --prune`,
  `git branch -D`).
- Deleting a branch never touches what must be kept: commits reachable from
  `main`, version tags, GitHub Releases, Actions run records and the
  repository rulesets. Never delete or move a tag or a release to clean up.
- The next version's `dev/` branch stays only while its development is
  active; abandoned work is either carried into a version or deleted after
  the owner agrees.

## Testing: two mandatory stages

Every release passes both stages. Stage A never substitutes for Stage B.
Stage A is what the change needs ("Tests: what is needed, once, without waiting
for them"): the static, privacy, unit and installer suites always, and the
browser, runtime and integration suites the change can affect. Stage B always
runs everything on the exact release commit, and nothing is published without
it.

### Stage A: local, on Instabox

```bash
. /data/home/captcha-plus-dev/env.sh && cd /data/home/captcha-plus-dev/repo
docker run --rm -v "$PWD:/mnt:ro" -w /mnt koalaman/shellcheck:v0.12.0 --severity=warning $(git ls-files '*.sh')
npm ci --include=dev && npm run build        # frontend build verification
npm ci --prefix tools/lint && npm run lint   # ESLint
npm ci --prefix tools/test                   # test-only packages (Playwright, SMTP server)
docker run --rm -v "$PWD:/src:ro" -w /src ghcr.io/astral-sh/ruff:0.17.7 check --no-cache .
docker run --rm -v "$PWD:/src:ro" -w /src ghcr.io/astral-sh/ruff:0.17.7 format --check --no-cache .
python3 tools/check-release.py               # version consistency
python3 tools/check-privacy.py --require-private && \
  python3 tools/check-privacy.py --require-private --history HEAD   # privacy and secrets
python3 tools/check-licenses.py              # licenses of installed and bundled packages
services/tianai/build-jar.sh --check         # bundled JAR reproduces from source
npm test                                     # unit and regression (host f9bca38)
ELECTERM_WEB_DIR=../hosts/0ea3040 npm test   # oldest supported host
ELECTERM_WEB_DIR=../hosts/5785b2c npm test   # Electerm Web 6.6.6
ELECTERM_WEB_DIR=../hosts/006a58b npm test   # Electerm Web 6.8.9, newest tested
npm run test:installer                       # installer, mocked system calls
npm run test:browser                         # real Chromium, stubbed vendor SDKs
npm run test:runtime                         # real Java Tianai service
tools/ci/integration/run.sh all              # real systemd/sudo/Nginx/Docker, disposable:
                                             # Debian 12 sudo.ws, Ubuntu 26.04 sudo-rs, BT/aaPanel layout,
                                             # docker-host: root BT-style Docker host, sibling containers
```

Run these one at a time. The browser and integration suites compete for the
machine's CPU and disk; running them together has produced a timeout that
does not reproduce alone. Before starting a run, confirm no earlier one is
still going (`pgrep -af 'integration/run.sh'`): two runs share log files and
produce garbage. A failure seen under contention is still rerun alone and
explained, never ignored. Keep `/data` below 90 % full, and check the root
disk before Stage A: Docker lives there, it cannot be grown, and the
integration containers need about 2 GB of it at their peak.

### Stage B: GitHub Actions

`.github/workflows/ci.yml` and `codeql.yml` run on every push. The required
checks are listed in `tools/ci/required-checks.txt` and enforced on `main` by
the repository ruleset. A job that only creates YAML or skips its work does
not count; failures are fixed at the cause, never by weakening assertions.

### Rulesets

`.github/rulesets/main.json` and `tags.json` record the active rulesets:

- `main`: no deletion, no force push, linear history, and every check in
  `tools/ci/required-checks.txt` must have passed (GitHub Actions only).
- `refs/tags/v*`: published tags cannot be moved or deleted.

Neither has bypass actors, including the owner. Change the files, the
required-checks list and the live ruleset together (`gh api -X PUT
repos/nljie1103/electerm-web-captcha-plus/rulesets/<id> --input <file>`);
`tools/check-release.py` fails when the files and the list differ, and the
release workflow fails when the live `main` ruleset no longer requires every
check.

### Naming test evidence

Always say which kind of evidence a result is: mocked unit test, real browser
with stubbed vendor SDK, real Java runtime, real integration in a disposable
container or runner (systemd, sudo, Nginx, Docker), emulated arrangement
(real software in a reproduced layout, for example the BT/aaPanel Nginx
layout and init-script unit without the panel itself), static analysis, or
not tested. Say whether a run was native (amd64 or arm64 runner) or under
emulation, and give interactive results as the confirmation counts the PTY
harness measured. Never report an environment as tested when it was only
simulated: the BT/aaPanel panel or sudo-rs count as tested only when
actually run.
Real commercial CAPTCHA accounts and production installations are tested
only by the owner, never by a development session.

## Release gate

1. Start from the latest `main`, or from the next version's `dev/` branch when
   it already exists.
2. Implement the change with regression tests, written before the fix where
   practical.
3. Pass the Stage A suites the change needs on Instabox.
4. Squash into the release commit on `release/vX.Y.Z`, one commit on top of
   `main`, and sign it.
5. Run `tools/start-release.sh vX.Y.Z` at once; do not wait for the required
   checks.
6. Answer every item and end the task. The pushed candidate has triggered the
   release workflow (`.github/workflows/release.yml`), which finishes on its own.

`tools/start-release.sh vX.Y.Z`, run by the owner's authenticated CLI with the
release commit checked out, creates the signed, annotated tag, pushes the
release branch (which starts the required checks), creates the owner's draft
Release and pushes the tag object as `refs/tags/candidate/vX.Y.Z`. It stops at
the first condition that does not hold, prints the workflow and Release URLs and
ends. It never touches `main` or the version tag. Run again after an
interruption, it first looks at what already happened.

A candidate is not a version: nothing installs from it and the ruleset for `v*`
does not protect it. When one of its checks fails, `main` is unchanged, no
version tag exists and the draft stays private; correct the cause, build a new
release commit of the same version and start again.

GitHub Actions then works without Instabox, a session or anyone waiting:

- **Verify** (read-only token): the tag and commit signatures, the owner
  identity of author, committer and tagger, GitHub's verified signature,
  version consistency, release notes, required checks and the maintainer
  privacy scan on the tagged commit. It waits up to 90 minutes for the checks
  and requires the newest run of every one to have succeeded. `main` must be at
  the commit or at its parent.
- **Publish** (`contents: write`, only after Verify succeeded and on the same
  tag object): `tools/promote-release.sh` fast-forwards `main` to the owner's
  commit (the ruleset refuses it without passing checks) and puts the owner's
  signed tag object in place as `vX.Y.Z`; it signs, commits and forces nothing.
  `tools/publish-release.py` gives the owner's draft the tagged
  title and description, publishes it, and verifies the publisher
  (`nljie1103`), state, latest version, notes and pinned installer. Then the
  version's temporary branches and its candidate ref are deleted as described
  under Branches.

It fails closed: after any failure the draft stays unpublished, or the run is
red. GitHub notifies the owner. Correct the cause; once `main` or the version tag
has moved, re-run that same workflow. Never move a version tag, never publish by
hand, never bypass a failed or missing check.
The workflow uses only the repository's own short-lived token. The signing key
and the owner's GitHub login are never stored in GitHub Actions.

## Privileged code

- The web process never gains general sudo. Host jobs perform fixed
  operations; the root helper accepts only fixed operations and fixed,
  root-owned plans.
- Treat sudoers rules, systemd units, the root helper, Nginx inspection and
  `.env` edits as security boundaries: validate ownership of every file and
  parent directory, refuse symlinks, guard against TOCTOU, and keep
  transaction journals, backups and rollback.
- Grants require explicit administrator consent in a terminal; ordinary
  upgrades never add privileges silently. Uninstall removes what install
  granted.
- Every installer action follows one order: read-only inspection, one plan,
  one confirmation, execution, verification, a result list. The plan names
  every change the run makes (installs, upgrades, new permissions,
  migrations, restarts, removals) and every permission it reuses. Only an
  explicit `y` accepts it; any other answer, closed input or no terminal
  changes nothing. Never add a second confirmation for another module of the
  same run, never mix default-yes and default-no prompts, and never treat
  sudo authentication used for inspection as consent. Modules consume the
  accepted plan through `consent.approved()` with the facts they act on, so an
  unplanned operation is refused and a changed host stops the run. Ask
  questions only for genuine ambiguity (several deployments, sites or
  services). Confirmation counts are part of the integration tests
  (`answer.py` fails on any extra or missing confirmation): new install 1,
  terminal upgrade or rollback 1, any other changing command 1, uninstall 1
  (the typed word UNINSTALL or PURGE instead of y), status, verify-proxy
  and backup 0,
  online update none.
- A new permission installed for a run is proven by that run's own restart
  when possible (one restart, not two) and removed again if the run fails.
- Every privileged change gets real integration coverage in the disposable
  container, including refusal paths.
- The root helper is `scripts/proxy-root.py` plus `scripts/proxy_config.py`,
  copied to hosts once with consent and never replaced by web updates.
  Changing either file changes what hosts run:
  - Record the digests of every released helper file in `RELEASED_HELPERS`
    (`scripts/proxy_repair/root_helper.py`); `tools/check-release.py` fails
    otherwise.
  - A compatible change keeps `PROTOCOL`; hosts keep using their installed
    files until an administrator upgrades in the terminal.
  - A security fix or an interface change increments `PROTOCOL` in both
    files; every host then needs one terminal re-authorization, and the
    release notes say so under `## 迁移`.
- Before Nginx parses anything as root, the helper verifies the whole
  include tree; never add an operation that runs `nginx -t`, `nginx -T` or a
  reload without that preflight.
- The Docker host agent (`scripts/docker_agent.py`, root) acts only within
  `agent/capabilities.json`. Online update and console repair are separate
  capabilities granted separately in the terminal; neither may imply the
  other, and a repair grant stays expiring and single use. The persistence
  guard needs no capability and always runs on root Docker hosts; it may
  only restore the marked Compose lines, recreate the one service or stop
  it. While `install.lock` is held it does only one thing: it kills a
  running container of the service that has no CAPTCHA Plus mount at all
  (never a partial or complete registration), then recreates it from the
  registered file once the lock is free. Holding the lock must never leave
  sign-in served with the host password alone. The container's only
  writable host path is its request folder; the other registration mounts
  are read-only: never mount the Docker socket, run privileged, add
  capabilities or mount other host paths for it. Everything in the
  request folder is untrusted (the official image runs as root): open it
  from its root-owned parent, examine entries through `O_PATH` without
  following links, accept only fixed JSON requests, and never take a path,
  URL, command or service from a request. Updates recreate only the
  registered service with `--pull never`.
- Persistence is a default, not an option: Docker installs register in the
  deployment's own Compose file (`compose_registration.py`; textual edits
  between the marker comments, verified with `docker compose config`, the
  original backed up), source installs with a systemd unit get the
  `50-captcha-plus.conf` startup guard, and both generated `config.js`
  files run `host-guard.js` before loading anything. Every failure of the
  registration must leave the host not serving sign-in rather than serving
  it with the password alone. When a host change breaks a path that
  `host-guard.js` checks, update `host-compat.js`, `host_compat.py` and the
  guard together; `test/host-compat.test.js` runs it against every pinned
  host.
- The management menu (`scripts/tui.py`) only chooses what install.py runs;
  install.py keeps its single plan and confirmation, also for the typed
  UNINSTALL and PURGE. Its structure is the owner's specification (v0.14.2):
  six categories and exit, `0` back everywhere, no duplicate entries, no
  security policy settings. `test/test_menu.py` pins it. Opening it must not
  ask GitHub, wake Tianai, restart or write anything.
- Online update and console proxy repair are separate permissions on every
  deployment type (Docker: `agent/capabilities.json`; source: options of the
  root-owned unit plus the helper's sudo rule). No flag, upgrade, repair or
  helper update may grant, renew or widen one of them on the side; only a
  terminal run that asks for exactly that does (`manager/access.py`,
  `test/test_permissions.py`).
- Everything a run that may ask says goes to the terminal the way its question
  does (`progress.show`): a line sent through a menu or a pipe can arrive
  later and stand where the answer is typed. No sleeps, no waiting for a pipe
  (`test/test_confirmation_line.py`).
- Whether an optional component can work in this place comes before the state
  of its files (`components.local_state`), and every view says the same. What
  is skipped on purpose is no fault. A request that cannot succeed is refused
  in the handler before anything is prepared, not only hidden in the menu, and
  ends as `refused`, not as a success with a footer. A request for one
  component never installs the extension again.
- Results are what an inspection finds afterwards (`manager/results.py`),
  never an exit status or an intention: a partial failure is reported as one,
  and a rollback is "verified" only when the earlier version, registration
  and behaviour were found again.
- Text shown to an administrator is Chinese or English, never both: write
  `lang.t('中文', 'English')` or a `中文 / English` pair, and give every fixed
  English message an entry in `manager/messages.py`
  (`test/test_localization.py` fails otherwise).
- The `electerm-captcha` command (`scripts/manage_cli.py`, launcher and
  records in `manager/command.py`) is part of the install plan
  (`management-command`) and of the uninstall plan when recorded; the
  update worker never installs or changes it. It reuses the menu and
  install.py and implements no installer logic of its own; read-only
  commands must stay read-only, and changes go through install.py's plan. Never overwrite or remove a
  file of that name the installer did not write, and never run, as root,
  an installed copy that others can modify. Tests redirect its state and
  bin directories; no test may write to the real ones.
- Every command and the menu take their deployments from
  `manager/inventory.py`: one list, one numbering, no guessing. An unattended
  command for one deployment needs an unambiguous one, `--yes` never chooses,
  and a plan is carried out only on the deployment it was shown for
  (`overview.describe`, checked by `consent.accept`). An empty name or path is
  an error, never the current directory.
- A port alone identifies no deployment: another one may have it on another
  address. Attribute listeners, answers and Nginx sites by address and
  evidence (`manager/listeners.py`), ask a service only at its own address,
  and say "configured" or "unknown" where nothing was seen.
- Changes of the sign-in CAPTCHAs from the host are decided in
  `settings/host-captcha.js` only, for the plan and the write alike. Never let
  a caller supply the resulting list, never leave none, never end up asking
  a vendor. A temporary change must stay enforceable by the service alone
  (`settings/captcha-change.js`): no host timer, no other process, and no
  release that lacks it may take over while one is in force; a standard
  uninstallation removes nothing before the change is read back as ended. The parameters
  are documented in the help and the guides, not advertised in the menu.
- Availability (`captcha/health.js`): only the monitor's probes change a
  state; nothing in a login request may change a state or choose how a
  slot is served. Failover stays off by default, replaces only a confirmed
  unavailable slot, keeps every other slot required, and fails closed when
  no renderer works. Commercial probes stay behind the failover setting.
- The root helper waits for a running operation (a bounded lock) instead of
  failing; callers must not add retries or sleeps around helper calls.

## Sign-in path rules (learned in v0.13.0)

- Any bounded record that refuses work when full (replay records, client
  tables, queues) must only be fillable by input that cost the sender
  something. Record what a provider accepted, not what anyone sent: a
  record of rejected tokens let free garbage refuse every honest login.
- Per-client state on the sign-in path uses `limits/identity.js`
  `clientKey(ip, RL_IPV6_PREFIX)`, never the raw address, so rotating IPv6
  addresses inside one network is one client everywhere.
- A full client table gives up an idle, unbanned entry instead of refusing
  every new client; it never drops a ban or an attempt in flight to make
  room. Refusing everyone is acceptable only when nothing can be dropped.
- No SQL is built from strings, including `VACUUM INTO` and code embedded
  in Python for `node -e`: bind values as parameters.
- The sign-in path does no synchronous disk sync per request: audit entries
  are queued and written once per event-loop turn (`index.js`).
- A performance change comes with a reproducible measurement in
  `tools/bench/` and its numbers before and after, recorded in
  `docs/performance.md` (rate limiting: `docs/rate-limiting.md`, "Cost"); a
  change without a measured gain is not made. Say what was simulated.
- Test addresses come from the documentation ranges (192.0.2.0/24,
  198.51.100.0/24, 203.0.113.0/24, 2001:db8::/32): the privacy scan
  refuses any other literal address in tracked files.

## Login page and vendor requests (learned in v0.14.0)

- `form.js` is sent uncompressed and uncached on every visit: only what must
  run before the form loads belongs in `ui/entry.js` and `ui/early.js`.
  Everything else is built into `client/` under hashed names.
- One loader for vendor SDKs (`ui/sdk-loader.js`), one place for the login
  page's requests (`ui/request.js`), one HTTP client for verification APIs
  (`captcha/vendor-http.js`). Do not add a second fetch, timeout or retry
  next to them.
- Nothing of a provider is loaded, preconnected or contacted unless it is in
  the visitor's challenge. SDKs come unmodified from the vendor, straight to
  the browser; never proxy, mirror or simulate them.
- A request that may have arrived is repeated only when the vendor documents
  an idempotency key for it. Connections are shared; tokens, answers and
  receipts never are.
- Parts of a challenge are independent: state that blocks one part must be
  kept per part (`entry.busy`), never per challenge or per page.
- "The provider gave no answer" (`captcha-unavailable`) and "the answer was
  wrong" stay different everywhere, and neither relaxes anything.
- An attempt at a vendor's widget has an element of its own and one outcome.
  A vendor's error ends it: what its script loads or draws later is taken
  away, its callbacks count for nothing, and only the visitor's retry, with a
  new challenge, starts another. Say what the vendor documents about an error
  code and nothing more; a widget that appears afterwards proves no cause.
- Browsers cache no subresource of an opaque-origin frame: whatever the
  Tianai frame needs is inside its document (`scripts/tianai-frame.js`).
- A click into the out-of-process test frame can be lost by Chromium:
  browser tests use `clickInFrame`.

## Release signature rules (learned in v0.14.0)

- `scripts/manager/signature.py` is the only verifier. It runs before
  anything of a download is executed, with keys from the copy that runs,
  never from the download. A failure stops the operation; there is no
  option to continue.
- `bootstrap.sh` pins the key and the SHA-256 of `signature.py`; after any
  change to that file update `local verifier=`. `tools/check-release.py`
  checks both, and that the fingerprint is in both installation guides and
  `SECURITY.md`; with `--tag` it verifies the tag as installers will.
- A release tag must have exactly the documented message and an Ed25519 SSH
  signature, or no installation accepts it. Check a new tag with
  `python3 -I scripts/manager/signature.py . vX.Y.Z` before pushing it.
- Key rotation: see the comment on `RELEASE_KEYS`. The new key ships in a
  release signed with the old one, never in the first release it signs.
- Test releases are signed with a throwaway key
  (`test/release_signing.py`); `CAPTCHA_PLUS_TEST_RELEASE_KEY` works only
  together with a test release source.

## Reverse proxy and login hostname rules (learned in v0.14.1)

- `proxy_config.analyze_route` answers "which server block does Nginx use for
  this name on this socket", never "which block mentions the name". A
  duplicate `server_name` matters only when the ignored block is ours.
- A repair succeeds only by `proof_check` against the address Nginx listens
  on, from two visitors, with forged headers. Neither `nginx -t`, a reload
  nor an untrusted certificate says anything about that.
- The console's permission, the last repair and what holds now are three facts
  with three lines (`status.repair_text`, `last_repair_text`, `real_ip_text`).
  Granting says that Nginx was not changed; a repair is suggested only where
  one is needed, never because nothing could be seen.
- **Docker and source installations are equally supported deployment methods**
  (the owner's rule of 2026-12-26; "the two reverse proxy methods" means these
  two, not the console and the terminal). One-click repair from the web console
  must really work for both, each with distribution Nginx and with
  BaoTa/aaPanel: four mandatory combinations. A result for one combination says
  nothing about another, and a terminal repair never stands in for the web
  console's; the terminal is verified separately.
- The evidence is one flow, the same for all four: `proxy-login`,
  `proxy-login-panel`, `docker-proxy-login` and `docker-proxy-login-panel`
  (`tools/ci/integration/proxy-login.sh`). A real browser presses Repair now,
  then solves a CAPTCHA, signs in, keeps its session over a reload, uses a
  terminal over its WebSocket, is identified by its own address and signs out,
  on both domains, beside a second deployment and an unrelated site. A syntax
  check, HTTP 200, a mocked test, a job queued by a script or a menu entry is no
  evidence. A change to the repair, its authorization or the console extends
  this flow.
- Say which environments were simulated. The BaoTa/aaPanel images reproduce the
  panel's layout, file modes, build and init script, not the panel. A change to
  how sites are found or authorized is also tried once on a genuine panel in a
  disposable container (its own installer, its own Nginx, sites its own code
  creates), and what differs there goes into the scenario; a real panel, a real CDN
  edge and the owner's servers are verified only where that really happened.
- Every delivery and status report has rows of its own for the reverse proxy and
  the compatibility matrix, also when a version changes nothing in it.
- One domain of a plan can become unusable (removed, edited). The helper
  leaves it out and names it; it never blocks the others and is never
  silent, neither in the terminal nor in the console (`notRepaired`).
- **An unprivileged installer cannot look at every Nginx file.** BaoTa/aaPanel
  closes `class/`, `vhost/` and more to everyone but root (mode 600 on the
  directories too, again every hour), and `/etc/captcha-plus-nginx` is closed as
  well. `Path.stat`, `is_file` and `exists` raise or say "no" there. Whatever
  looks at a loaded Nginx file goes through `proxy_repair/site_files.py`, which
  asks the administrator's sudo with the same demands; being refused is never
  read as "missing" or as "trusted". v0.15.0 could neither be installed from
  source nor authorized on a genuine aaPanel this way, while every simulated
  test passed: the panel scenarios therefore close these directories as the
  panel does.
- A new helper operation needs: `ACTIONS`, `EARLIER_ACTIONS` with the rule it
  replaces, a fallback for hosts whose helper does not have it, and the
  released digests in `RELEASED_HELPERS`.
- A standalone container has no file that describes it. `standalone.py` reads
  the definition from the container each time; the record only keeps the
  registration. Never derive a container from the record while one exists.
- `captcha/hostnames.js` decides who may get a fallback: only a hostname in
  state `expected`. Every new vendor error starts as "not an outage"; the
  health monitor's own probes are the only source of an outage.
- A new saved setting cannot be read by the release before it. Say so in the
  release notes under rollback.

## Delivery report

For every release, in English (see "Language"), as soon as the release workflow
has been triggered: every reported item in the table described under "Every
reported item gets its own answer", with its totals; the implementation results;
the test results, naming the commit each belongs to and saying which
are real and which simulated or emulated; the remaining limitations, with the
migration steps for existing hosts; what is still being verified by automation;
genuine blockers that need the owner; and the commit URL, the Release URL and the
release workflow URL. The Release is still pending at that moment: say so, and
never state that a workflow passed or a Release is public unless that was
verified.
