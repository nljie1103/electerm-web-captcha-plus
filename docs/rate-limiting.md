# Rate limiting and resource protection

[简体中文](rate-limiting.zh-CN.md) · **English**

Since v0.12.0 every protected path of CAPTCHA Plus goes through one protection
engine (`limits/`): CAPTCHA issuance and regeneration, CAPTCHA verification,
password submissions, second-factor codes, email codes and the health
monitor's own probes. It limits how often a request may arrive (per client,
per browser session and for all visitors together), how much local work may
run at once, and how much each CAPTCHA provider may be used. The limits are
set on the console page **Rate Limiting & Resource Protection**
(限流与资源保护), saved and rolled back like every other setting, and applied
without a restart.

The engine knows operations, identities and resources, not HTTP or Electerm.
`login/captcha.js`, `login/second-factor.js` and `index.js` ask it before any
expensive work and turn a refusal into an HTTP answer.

## What a refused request gets

| Answer | When | Body |
|:---|:---|:---|
| `429` with `Retry-After` | a rate limit, a concurrency limit, a provider or rendering budget, the account backoff | `{"error":"rate-limited"}` |
| `503` with `Retry-After` | the bounded queue is full or its wait ran out, or the server itself is overloaded (event loop delay) | `{"error":"server-busy"}` |

`Retry-After` is whole seconds, at least 1 and at most 3600, computed from
the exact time the oldest counted event leaves its window. The login form
shows "Too many requests. Please wait a moment before trying again." /
"请求过于频繁，请稍后再试。" (or "The server is busy…" / "服务器繁忙…" for
503), counts down, and does not offer a new CAPTCHA before that time.

A refusal never changes a CAPTCHA part: a part that could not be verified
because of a limit is neither failed nor consumed, and a refused sign-in never
reaches the password check.

## Identities

- **Client address.** Only the host's trusted IP source decides it
  (`PLUS_LOGIN_IP_SOURCE`, see [install.md](install.md)); request headers that
  the client controls are never read. Behind a reverse proxy without a trusted
  IP source every visitor is the proxy address and shares one per-client
  budget; the global limits are unaffected.
- **IPv6 networks.** IPv6 addresses are counted by their network prefix
  (`RL_IPV6_PREFIX`, default /64), so rotating addresses inside one assigned
  network does not create new budgets. IPv4-mapped IPv6 addresses count as
  IPv4.
- **Browser sessions.** The CAPTCHA cookie is a server-issued value of
  64 hexadecimal digits whose second half is an HMAC of the first under a
  per-process key. A value the server did not issue is not a session; a client
  that discards or forges the cookie gets a new session, and the per-client
  and global limits still apply to it.
- **Account.** Electerm Web has one administrator account, so account
  protection is one bounded backoff for the whole host.

## Algorithm

Every limit is an exact sliding window over a monotonic clock: an event is
admitted when, for every rule that applies, the events in the last second
(minute, hour) plus its cost do not exceed the limit. There is no fixed window
and therefore no burst at a window boundary: at most `limit` events fall in
any interval of that length. A change of the system clock neither frees nor
blocks budget.

Admission is all-or-nothing and synchronous. Every rule of an operation (per
client, per session, global, provider, rendering budget) is checked first and
only then recorded, with no wait in between, so concurrent requests cannot
oversubscribe a budget and an available budget never overrides an exhausted
one. Concurrency permits are taken after the rate check; when a permit has to
wait and the wait fails, the reservations of the work that never ran are given
back.

## Defaults and ranges

Per-client limits (per IP and per session) accept 0, which turns off that one
limit. Global, provider, rendering and concurrency limits cannot be 0. Every
value is a whole decimal number inside its range; anything else (a sign, a
fraction, an exponent, NaN) is refused by the console and by the server. A
per-second limit above its per-minute limit, or a per-client concurrency above
the global one, is refused as a contradiction.

| Group | Setting | Default | Range |
|:---|:---|---:|:---|
| Switches | `RATE_LIMIT_ENABLED` | 1 | 0 or 1 |
| | `RATE_LIMIT_AUDIT` | 1 | 0 or 1 |
| Per IP | `RL_IP_ISSUE_PER_SECOND` / `_PER_MINUTE` / `_CONCURRENCY` | 2 / 8 / 1 | 0–20 / 0–120 / 1–8 |
| | `RL_IP_VERIFY_PER_SECOND` / `_PER_MINUTE` / `_CONCURRENCY` | 6 / 30 / 2 | 0–30 / 0–300 / 1–8 |
| | `RL_IP_LOGIN_PER_SECOND` / `_PER_MINUTE` / `_CONCURRENCY` | 2 / 10 / 2 | 0–20 / 0–120 / 1–8 |
| | `RL_IP_REGENERATE_PER_SECOND` / `_PER_MINUTE` | 2 / 12 | 0–20 / 0–120 |
| Per session | `RL_SESSION_ISSUE_PER_SECOND` / `_PER_MINUTE` | 2 / 8 | 0–20 / 0–120 |
| | `RL_SESSION_VERIFY_PER_MINUTE` | 30 | 0–300 |
| Global | `RL_GLOBAL_ISSUE_PER_SECOND` / `_PER_MINUTE` | 10 / 60 | 1–100 / 1–3000 |
| | `RL_GLOBAL_VERIFY_PER_SECOND` / `_PER_MINUTE` | 30 / 300 | 1–300 / 1–6000 |
| | `RL_GLOBAL_LOGIN_PER_SECOND` / `_PER_MINUTE` | 20 / 120 | 1–200 / 1–3000 |
| | `RL_GLOBAL_REGENERATE_PER_SECOND` / `_PER_MINUTE` | 20 / 120 | 1–200 / 1–3000 |
| Concurrency | `RL_GENERATION_CONCURRENCY` / `RL_VERIFICATION_CONCURRENCY` / `RL_LOGIN_CONCURRENCY` | 4 / 8 / 8 | 1–16 / 1–32 / 1–32 |
| Rendering | `RL_RENDER_PER_SECOND` / `_PER_MINUTE` / `_CONCURRENCY` | 10 / 60 / 4 | 1–100 / 1–3000 / 1–16 |
| Providers | `RL_NATIVE_*`, `RL_JS_*`, `RL_SLIDER_*` | 10 / 60 / 4 | 1–100 / 1–3000 / 1–16 |
| | `RL_ALTCHA_*` | 20 / 120 / 4 | 1–200 / 1–6000 / 1–16 |
| | `RL_TIANAI_GENERATE_*` | 5 / 60 / 2 | 1–50 / 1–1200 / 1–8 |
| | `RL_TIANAI_VERIFY_*` | 10 / 120 / 4 | 1–100 / 1–2400 / 1–16 |
| | `RL_COMMERCIAL_VERIFY_*` (each commercial provider) | 10 / 120 / 4 | 1–100 / 1–2400 / 1–16 |
| Weights | `RL_WEIGHT_NATIVE`, `_JS`, `_SLIDER`, `_ALTCHA`, `_TIANAI` | 1 | 1–10 |
| Account | `RL_ACCOUNT_PROTECTION` | 1 | 0 or 1 |
| | `RL_ACCOUNT_FAILURES` / `_WINDOW_SECONDS` / `_MAX_DELAY_SECONDS` | 5 / 900 / 60 | 2–100 / 60–86400 / 1–900 |
| Queue and load | `RL_QUEUE_LENGTH` / `RL_QUEUE_WAIT_SECONDS` | 8 / 2 | 0–64 / 1–10 |
| | `RL_EVENT_LOOP_LIMIT_MS` | 1000 | 200–10000 |
| Second factor and email | `RL_MFA_IP_PER_MINUTE` / `RL_MFA_GLOBAL_PER_MINUTE` | 10 / 60 | 0–120 / 1–600 |
| | `RL_RECOVERY_GLOBAL_PER_MINUTE` | 5 | 1–60 |
| | `RL_EMAIL_IP_PER_HOUR` / `RL_EMAIL_GLOBAL_PER_HOUR` | 10 / 30 | 0–60 / 1–600 |
| Health checks | `RL_HEALTH_PER_MINUTE` / `RL_HEALTH_CONCURRENCY` | 30 / 2 | 5–600 / 1–4 |
| IPv6 | `RL_IPV6_PREFIX` | 64 | 32–128 |

`limits/catalog.js` is the single source of these values; the server, the
console and this table use it. `.env.example` lists every field with its
default.

## Mandatory ceilings (no downgrade)

The upper end of each range is also a ceiling that always applies:

- With `RATE_LIMIT_ENABLED=0` only the per-client and per-session limits are
  off. Every global, provider, rendering and concurrency limit becomes its
  ceiling (for example 100 issuances a second, 16 generations at once), so
  turning the policy off never removes the protection of the server itself.
- A value above its ceiling cannot be saved.
- An invalid change (out of range, contradictory, malformed) is refused before
  anything changes: the active policy and every counter stay as they were.
- Internal state is bounded: at most 8192 tracked clients, 4096 tracked
  sessions, 64 queued requests and 50 recent events. When every client slot
  holds an active record, a new client shares one overflow record with the
  same limits; active records are never evicted, so flooding the service with
  new addresses cannot reset an attacker's own record, and a full table never
  fails open. Records without events are removed at once, so refused requests
  hold no slot.
- A rate limit is never a provider failure. The health monitor and the
  failover engine never see refusals, and probe failures while issuance is
  saturated are inconclusive, so no limit can switch sign-in to a weaker
  CAPTCHA.

## Concurrency and queues

Generation, rendering, each provider and verification have global gates.
When a gate is full a request may wait in a bounded first-in-first-out queue
(`RL_QUEUE_LENGTH`, at most `RL_QUEUE_WAIT_SECONDS`); a full queue or a wait
that runs out answers 503. A cancelled request leaves the queue. Sign-in and
health probes never queue. Per-client concurrency (per IP, and one issuance at
a time per session) refuses at once. Each permit is released exactly once,
however the operation ends.

## Resource budgets and multi-CAPTCHA sign-ins

Local CAPTCHA work (native and JavaScript character images, the slider,
ALTCHA and Tianai generation) spends its provider budget and the shared
rendering budget with its weight. A request that issues several parts
reserves all of them at once; parts that are never generated (for example a
deferred Tianai part the visitor never opens) are given back when the request
ends, and a generation that ran is never refunded, even when it failed. A
fallback renderer chosen later is admitted against the same budgets.
Verification of Tianai and of each commercial provider has its own budget, so
one provider cannot use another's quota.

A part that is done again after it expired or failed spends the regeneration
limits. Where it needs local work (an image, a slider, ALTCHA, Tianai or a
fallback) it is an issuance as well. A commercial widget costs this server
nothing to show again, so it does not use up the allowance for new pages: a
visitor whose five commercial CAPTCHAs expired together can do all of them
again.

The security console has limits of its own that no setting changes: five
wrong passwords in five minutes per session and twenty a minute in total, ten
code checks and sixty changes a minute, one test message in 15 seconds and
ten an hour.

The console warns when a valid policy cannot serve one sign-in with the
selected CAPTCHAs (for example a rendering budget below the weights of the
selected parts, or fewer verifications a second than parts).

## Account protection

After `RL_ACCOUNT_FAILURES` failed passwords within `RL_ACCOUNT_WINDOW_SECONDS`
that got past the CAPTCHA, every further sign-in waits 1, 2, 4… seconds, at
most `RL_ACCOUNT_MAX_DELAY_SECONDS`. Failures rejected at the CAPTCHA stage do
not count. A successful sign-in clears it. Allowlisted addresses are exempt
from the account backoff, never from the per-client and global limits.
One visitor with a verified address counts for less than half of what is
needed, however often he fails: it takes the failures of several to make
everybody wait. Where addresses are not verified every failure counts.

The existing login guard (`ENABLE_LOGIN_IP_BAN`, `ENABLE_LOGIN_GLOBAL_PAUSE`)
keeps its settings; its refusals are counted in the same statistics
(`ip-ban`, `login-backoff`). Since v0.13.0 it identifies clients the same way
as these limits: an IPv6 client is its network (`RL_IPV6_PREFIX`, /64 by
default), so rotating addresses inside one network no longer escapes a ban.
It tracks at most 4096 clients; when that table is full, the client whose
last failure is oldest and that is neither banned nor signing in gives way.
Only a table made entirely of bans and attempts in flight refuses new
clients (`login-busy`), so a ban is never dropped to make room.

## The host's own backoff

The official host counts every sign-in that does not succeed per TCP peer and
backs off after five (src/app/lib/browser-auth.js). Three things are easily
confused: the limits above, which are CAPTCHA Plus's own and count per verified
client; the account backoff, the global pause and the global limits, which are
shared on purpose; and this backoff, which the host shares among all visitors of
a proxy only because it cannot tell them apart. Since v0.16.3 CAPTCHA Plus
keeps the host's count per visitor where the address is verified
(login/visitor-budget.js); otherwise it is shared as before
([install.md](install.md#the-hosts-login-backoff-behind-a-proxy)).

## Monitoring

- **Console:** the page shows, from the same figures as the command below: the
  use of each global limit, each local CAPTCHA resource and each provider in the
  last second and the last 60 seconds, next to its limit, and the work running
  now; temporary bans and the global pause; tracked visitors; the account
  backoff and whether the service is under pressure. Requests received and
  requests refused, by reason, are two separate lists for the last 60 seconds,
  hour and 24 hours. A refused request uses nothing of a limit. It refreshes
  every 10 seconds.
- **Command:** `electerm-captcha limits` (or `limits status`) prints the same
  status, read-only, from `limits-status.json`, which the running extension
  writes atomically with mode 0600 in its settings directory every 30 seconds,
  and the state of each CAPTCHA service.
  It never contacts the web service and changes nothing. A status older than
  90 seconds is reported as possibly stale.
- **Audit log:** with `RATE_LIMIT_AUDIT=1` an entry `rate-limit-engaged` or
  `resource-overload` is written at most once every five minutes.

No statistic, status file or audit entry contains an address, a session, an
account or a secret: counters are aggregated in fixed time buckets.

## Cost

`node --expose-gc tools/bench/limits.js` measures the engine. On a 4-core x86_64 machine with Node.js 24
(the development machine of v0.12.0), the median admission took 3.5 µs for a CAPTCHA issuance with one local
rendering reservation, 2.4 µs for a verification and 1.8 µs for a sign-in; a refusal took 1.5 µs. Each tracked
client used about 470 bytes of heap on the issuance path, and a full table of 8192 clients about 2.4 MB. With every
client and session table full at once (six client tables, two session tables), that comes to about 17 MB, a bound
that the mandatory ceilings keep out of reach in practice. Numbers depend on the machine; run the script to measure
yours.

`node tools/bench/login-path.js <directory>` measures the rest of the sign-in path on the disk that holds
`<directory>`. On the same machine (ext4, v0.13.0), the login guard admitted a client in 4.2 µs (median) with 4000
clients tracked, down from 24.5 µs in v0.12.0. Every sign-in writes one audit entry; one entry in its own transaction
took 1.2 ms (median), mostly waiting for the disk. Since v0.13.0 the entries of one event-loop turn are written in one
transaction, so a burst of 20 sign-ins costs 1.0 ms instead of 19 ms.

## Restart and several instances

All counters live in the memory of one process. A restart starts them again
(and clears the account backoff); the saved limits stay. Several processes of one
site are not supported, because the host keeps its sessions per process; each of
them would also count separately. CAPTCHA Plus says so when it notices them, and
a second process can wait for its turn
([One site, one process](install.md#one-site-one-process)).

## Upstream protection

CAPTCHA Plus protects its own work. It cannot protect the host against
traffic that never reaches the extension or against bandwidth exhaustion, so
keep a limit at the reverse proxy as well, for example with Nginx:

```nginx
limit_req_zone $binary_remote_addr zone=electerm_login:10m rate=5r/s;
location ~ ^/api/login(/challenge)?$ {
  limit_req zone=electerm_login burst=10 nodelay;
  proxy_pass http://127.0.0.1:8082;  # the address Electerm Web listens on
}
```

Keep the proxy's limits above CAPTCHA Plus's per-client limits, so that a
visitor sees CAPTCHA Plus's answer and its `Retry-After`. The pattern leaves
out the login page's own files under `/api/login/client/` (since v0.14.0):
public, cacheable and served from memory. A limit on all of `/api/login`, as
this page suggested before, still works; a first visit asks for up to three
of these files.

## Migration from v0.11

No action is needed. The new settings start at their defaults; the previous
fixed issuance limit of 8 CAPTCHAs a minute per address is the default of
`RL_IP_ISSUE_PER_MINUTE`. Saved settings, the login guard and every provider
keep working as before.

Rolling back to a release before v0.12.0 is safe only while no rate limiting
setting has been saved: older releases refuse a settings store that holds
fields they do not know, and CAPTCHA Plus then does not start. After a save
on this page, restore the copy of `settings.sqlite` and `settings.key` taken
before the upgrade (online updates keep it in `captcha-plus/update-backups`)
together with the rollback, while the service is stopped.
