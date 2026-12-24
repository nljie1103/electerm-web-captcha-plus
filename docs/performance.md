# Performance

[简体中文](performance.zh-CN.md) · **English**

What a visitor waits for between opening the login page and a usable CAPTCHA, and what this server
spends on it. Every number on this page comes from a script in `tools/bench/` and compares two
releases on the same machine under the same conditions. How it works is described in
[architecture.md](architecture.md#the-login-pages-files-and-requests); the cost of rate limiting is
in [rate-limiting.md](rate-limiting.md#cost).

## What is real and what is simulated

| | Real | Simulated |
| --- | --- | --- |
| `tools/bench/login-page.js` | Chromium, the official host's production build (`f9bca38`), this extension, HTTP, TLS, the browser cache, the Tianai service with Java | the vendors' SDKs (local TLS servers under the vendors' names, with scripts of about the real size) and the network: a relay that adds round-trip time to every connection, handshakes included, and shares the bandwidth between the connections |
| `tools/bench/server.js` | this extension's HTTP client, TLS, the Tianai service with Java | the vendor's verification API and the distance to it |

No commercial account, no vendor and no production server was used. A vendor's own challenge (its
frame, its risk analysis) comes on top of these times and is not changed by this extension. Absolute
times depend on the machine; compare the two columns, not the milliseconds with another machine's.

## The login page, v0.13.0 → v0.14.0

Milliseconds from the host's request for the login form until **every** CAPTCHA can be used, median
of 7 visits (weak network: 5) on a 2-core x86_64 machine with Node.js 24. *First visit*: empty cache.
*Next visit*: the same browser again.

**Mobile network: 80 ms round trip, 10 Mbit/s**

| | First visit, ms | Next visit, ms |
| --- | --- | --- |
| Turnstile | 878 → 475 | 410 → 342 |
| Turnstile + hCaptcha + reCAPTCHA | 1,270 → 1,000 | 425 → 351 |
| Character image | 654 → 289 | 437 → 358 |
| ALTCHA | 635 → 318 | 436 → 366 |
| Character image + Turnstile | 915 → 485 | 440 → 353 |
| Tianai (ready to click) | 620 → 241 | 410 → 328 |
| Password field (Turnstile) | 524 → 240 | 330 → 342 |

**Weak network: 300 ms round trip, 1.5 Mbit/s**

| | First visit, ms | Next visit, ms |
| --- | --- | --- |
| Turnstile | 3,642 → 1,937 | 1,915 → 954 |
| Turnstile + hCaptcha + reCAPTCHA | 6,335 → 4,812 | 1,756 → 664 |
| Character image | 2,635 → 930 | 2,012 → 1,070 |
| ALTCHA | 2,560 → 1,525 | 1,921 → 988 |
| Character image + Turnstile | 3,747 → 1,989 | 2,188 → 1,056 |
| Tianai (ready to click) | 2,530 → 859 | 1,746 → 954 |
| Password field (Turnstile) | 2,209 → 864 | 1,581 → 605 |

**Local network: 2 ms round trip, 1 Gbit/s**

| | First visit, ms | Next visit, ms |
| --- | --- | --- |
| Turnstile | 367 → 325 | 353 → 329 |
| Turnstile + hCaptcha + reCAPTCHA | 393 → 344 | 374 → 342 |
| Character image | 365 → 359 | 365 → 357 |
| ALTCHA | 355 → 354 | 368 → 355 |
| Character image + Turnstile | 378 → 356 | 381 → 348 |
| Tianai (ready to click) | 349 → 330 | 350 → 333 |
| Password field (Turnstile) | 330 → 325 | 330 → 329 |

**Traffic caused by the login form** (the same on every network)

| | First visit, KB | Next visit, KB | First visit, requests | Next visit, requests |
| --- | --- | --- | --- | --- |
| Turnstile | 213 → 34 | 198 → 2 | 3 → 4 | 2 → 2 |
| Turnstile + hCaptcha + reCAPTCHA | 494 → 315 | 198 → 2 | 6 → 7 | 2 → 2 |
| Character image | 206 → 27 | 206 → 10 | 2 → 3 | 2 → 2 |
| ALTCHA | 198 → 53 | 198 → 2 | 2 → 4 | 2 → 2 |
| Character image + Turnstile | 222 → 43 | 206 → 11 | 3 → 4 | 2 → 2 |
| Tianai | 354 → 129 | 353 → 81 | 9 → 5 | 9 → 3 |

Kilobytes and requests include the vendors' (simulated) scripts. Except for Tianai, the first visit
makes one or two requests more because the form is a file of its own; the browser then keeps it.

From the click on a Tianai challenge, as soon as it is shown, until it can be solved:

| Network | First visit, ms | Next visit, ms |
| --- | --- | --- |
| Mobile network | 595 → 336 | 439 → 280 |
| Weak network | 2,948 → 1,432 | 2,145 → 1,284 |
| Local network | 126 → 134 | 128 → 126 |

On a fast network the host's own page takes most of the time, and little can be gained. What changed:

- **The challenge and the vendor scripts no longer wait for the form.** The first script is a loader
  of 1.2 KB instead of 197 KB, and the host sends it uncompressed on every visit. The challenge
  request, the connections to the vendors and the form itself start together.
- **The form is cached.** Its files are compressed, named by their content and kept by the browser.
  Code for a provider that is not shown is not loaded.
- **The Tianai widget is one cached document** instead of six files that no browser caches for a
  sandboxed frame, and it is fetched while the visitor reads the page.

## The server, v0.13.0 → v0.14.0

Median (95th percentile) on a 4-core x86_64 machine with Node.js 24 and Java 21, 20 runs each (verification: 5).

| | v0.13.0 | v0.14.0 |
| --- | --- | --- |
| Verification request to a vendor 80 ms away, sign-ins 10 s apart | 254 ms (281) | 83 ms (85) |
| Tianai: start and first challenge | 726 ms (877) | 651 ms (774) |
| Tianai: processor time for the start | 580 ms (640) | 400 ms (430) |
| Tianai: every further challenge | 29 ms (56) | 29 ms (41) |
| Tianai: memory after 20 challenges | 180 MB (184) | 95 MB (96) |
| Rate limiting: admitting a challenge / a verification | 3.5 / 2.3 µs | 2.9 / 2.1 µs |

The rate limiting engine was not changed for speed; its cost stays within the variation between runs.
Under a constant load of two challenges at a time Tianai uses the same processor time per challenge as
before, and each takes about 27 instead of 21 ms.

- **Verification.** A connection to the vendor is opened when the challenge is issued and kept for
  45 seconds, so the verification no longer pays for DNS, TCP and TLS after the visitor's last click.
  Node's `fetch`, used before, keeps an idle connection for 4 seconds. Only connections are shared.
- **Tianai.** The serial collector and the first compiler tier suit a small, mostly idle service. The
  host no longer waits for Java when it starts, and a sleeping service starts when a login page that
  shows Tianai is opened, not at the click. The idle sleep settings are unchanged.

## Tried and left alone

- Rendering several local challenges in parallel: after the first one each takes 1 to 7 ms, less than
  the coordination would cost. The first of a kind (up to 390 ms for the slider) is slower because its
  library loads then.
- Repeating a slow vendor script or a verification: it would add load where the network is already
  slow, and a token that may have arrived must not be sent twice.
- Proxying or caching vendor scripts on this server: it would replace each visitor's own network
  identity with the server's, which the vendors' risk analysis depends on.

## Measure it yourself

```bash
npm ci && npm run build && npm run setup && npm ci --prefix tools/test
ELECTERM_WEB_DIR=/path/to/built/electerm-web CHROMIUM_PATH=/usr/bin/chromium \
  node tools/bench/login-page.js --runs 7 --profile lan,4g,weak
node tools/bench/server.js
```

`--extension DIR` measures another built checkout, for example an earlier release, under the same
conditions.
