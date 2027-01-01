# Commercial CAPTCHA provider setup

[简体中文](providers.zh-CN.md) · [Project home](../README_en.md)

This guide explains how to obtain the credentials used by CAPTCHA Plus. It is adapted from the original Plus provider guide, with key acquisition paths reviewed against vendor documentation on December 7, 2026. Real commercial account acceptance, costs, regional eligibility and quotas are not certified. Check the provider's console before enabling billing.

Prepare the actual HTTPS hostname and an authenticated Electerm Web installation. Set PUBLIC_ORIGIN to the actual HTTPS origin. Use a separate test instance, keep host recovery access, and never put secrets in Git, screenshots or client-side code. A hostname field contains only the hostname (not the scheme, path, port or trailing slash).

| Provider | Selection | Console |
| --- | --- | --- |
| Cloudflare Turnstile | turnstile | [Cloudflare](https://dash.cloudflare.com/) |
| Google reCAPTCHA Enterprise | recaptcha | [Google Cloud](https://console.cloud.google.com/) |
| hCaptcha | hcaptcha | [hCaptcha](https://dashboard.hcaptcha.com/) |
| Tencent Cloud CAPTCHA | tencent | [China](https://console.cloud.tencent.com/captcha) / [International](https://console.tencentcloud.com/captcha) |
| GeeTest GT4 | geetest | [Getting started](https://docs.geetest.com/gt4/overview/guide/beginner) |

Local image, legacy slider and ALTCHA require no vendor account. See the [Tianai companion service](../services/tianai/README.md) for self-hosted Tianai.

The commercial providers above and the local providers work wherever CAPTCHA Plus is installed. The built-in Tianai provider does not: it is not supported inside directory trees that BaoTa (BT Panel) resets permissions on, and stays disabled there. See [where CAPTCHA Plus and Tianai are supported](compatibility.md).

## Cloudflare Turnstile

1. Sign in to Cloudflare and open Turnstile. Create a widget and give it a recognizable name.
2. Add the real login hostname under hostname management. Managed mode is recommended; a visual challenge is not guaranteed every time.
3. Copy the widget's Sitekey and Secret key. Moving your DNS to Cloudflare is not required.
4. Enter the fields below in the Turnstile panel. Use actual keys: fixed vendor test keys are rejected by this extension for login protection.

| Console field | Extension field |
| --- | --- |
| Sitekey | TURNSTILE_SITE_KEY |
| Secret key (private) | TURNSTILE_SECRET_KEY |
| Login hostname | TURNSTILE_HOSTNAME |

The backend requires successful Siteverify, the configured hostname, action login, and the specific challenge ID in cdata. [Create a widget](https://developers.cloudflare.com/turnstile/get-started/widget-management/dashboard/) · [Server-side validation](https://developers.cloudflare.com/turnstile/get-started/server-side-validation/).

## Google reCAPTCHA Enterprise

The extension uses the Enterprise assessments API (also branded Google Cloud Fraud Defense), with a website Checkbox key. The site key and Google Cloud API key are distinct. Do not use a legacy SiteVerify secret.

### 1. Choose a Google Cloud project

Open the [project selector](https://console.cloud.google.com/projectselector2/home/dashboard), create or choose a project, and record the project ID (not the display name or numeric project number). Keep the same project selected throughout. Review billing and quota requirements.

### 2. Enable the API

Open [reCAPTCHA Enterprise API](https://console.cloud.google.com/apis/library/recaptchaenterprise.googleapis.com) and enable it in that project. The service name is recaptchaenterprise.googleapis.com.

### 3. Create the website key

Open [reCAPTCHA management](https://console.cloud.google.com/security/recaptcha). Create a key for Web, add the exact login hostname, and keep domain validation enabled. In the challenge options choose a Checkbox key. Do not choose a score-only or invisible key. Check the created key type and copy its Key ID, not a legacy secret.

### 4. Create a Google Cloud API key

Open [APIs & Services → Credentials](https://console.cloud.google.com/apis/credentials) in the same project. Choose Create credentials → API key. Restrict the key to reCAPTCHA Enterprise API. If the service is absent, return to step 2.

Restrict application access to a stable server egress IP when available. HTTP referrer restrictions are not suitable for this backend call. In a test environment with dynamic egress, protect the key and restrict its API scope. Do not substitute OAuth credentials or service account JSON.

### 5. Map the fields

| Console field | Extension field |
| --- | --- |
| Project ID | RECAPTCHA_PROJECT_ID |
| Website Checkbox Key ID | RECAPTCHA_SITE_KEY |
| Google Cloud API key (private) | RECAPTCHA_API_KEY |
| Login hostname | RECAPTCHA_HOSTNAME |
| Minimum risk score | RECAPTCHA_MIN_SCORE (default 0.5, allowed 0.1–1.0 in 0.1 increments) |

Start with the default threshold. Explicitly rendered checkbox widgets do not require an action. Assessments omit expectedAction and accept a missing or empty action; a nonempty action other than LOGIN remains rejected. A valid token, exact hostname and finite score at or above the threshold remain required. The console labels the effective default score of 0.5 and distinguishes verification failures by category.

| Symptom | Check |
| --- | --- |
| Invalid key type | Web Checkbox key; not the API key or score key |
| Domain error | Actual login hostname in the site key |
| Frontend success, login denied | Enabled API, matching project, API key restrictions, quota, risk score |
| Widget does not load | Browser access to Google and backend access to recaptchaenterprise.googleapis.com |

[Create website keys](https://docs.cloud.google.com/recaptcha/docs/create-key-website) · [Checkbox integration](https://docs.cloud.google.com/recaptcha/docs/instrument-web-pages-with-checkbox) · [Create assessments](https://docs.cloud.google.com/recaptcha/docs/create-assessment-website) · [API keys](https://docs.cloud.google.com/docs/authentication/api-keys).

## hCaptcha

1. Register or sign in to the [dashboard](https://dashboard.hcaptcha.com/), then choose the applicable plan.
2. Create a site in Sites, configure the real hostname, and copy the Sitekey.
3. Obtain the verification Secret from the account's secret management settings. Rotating it can affect other applications using that secret.
4. Check domain allowlisting in the site's settings. If enabled, include the login hostname and check detected-domain status.
5. Enter the public UUID Sitekey and the matching private secret. Fixed test keys are not accepted.

| Console field | Extension field |
| --- | --- |
| Sitekey | HCAPTCHA_SITE_KEY |
| Secret (private) | HCAPTCHA_SECRET_KEY |

Backend verification sends the expected sitekey and checks the Siteverify verdict. The extension does not check the hostname hCaptcha reports: hCaptcha documents it as derived from the browser, not for authentication, and possibly `not-provided` under load, so domain allowlisting in the dashboard is the hostname control. [Developer docs](https://docs.hcaptcha.com/) · [Domain allowlisting](https://docs.hcaptcha.com/domain-allowlisting).

## Tencent Cloud CAPTCHA

1. Choose the account region: [China](https://console.cloud.tencent.com/captcha) or [international](https://console.tencentcloud.com/captcha). Do not mix region-specific application IDs or API credentials.
2. Activate CAPTCHA as applicable and create a Web application, set the business scenario and actual domain whitelist. Copy CaptchaAppId and AppSecretKey from the CAPTCHA list.
3. In [CAM](https://console.cloud.tencent.com/cam/user), create a dedicated sub-account with only the necessary CAPTCHA verification permissions. Tencent's verification guide discusses QcloudCaptchaFullAccess; narrow permissions further when possible. Use the appropriate regional console.
4. Create the API credentials in [API key management](https://console.cloud.tencent.com/cam/capi). Copy SecretId and SecretKey. These are separate from the CAPTCHA application's two credentials.
5. Configure all fields. If interaction is required every time, review the application's security policy, choose a slider challenge and disable provider-side intelligent/no-interaction bypass where appropriate. The extension cannot infer physical interaction from a successful ticket.
6. CaptchaAppId encrypted authentication (aidEncrypted) is not supported by this implementation. Do not enable it for this integration. The extension disables automatic checking and rejects disaster-recovery tickets and invalid verification results.

| Console field | Extension field |
| --- | --- |
| Account region | TENCENT_REGION (cn or intl) |
| CaptchaAppId (numeric application ID, not account APPID) | TENCENT_APP_ID |
| AppSecretKey (private) | TENCENT_APP_SECRET |
| API SecretId (private) | TENCENT_SECRET_ID |
| API SecretKey (private) | TENCENT_SECRET_KEY |

China uses TJCaptcha.js and captcha.tencentcloudapi.com; international uses TJNCaptcha-global.js and captcha.intl.tencentcloudapi.com. Both use DescribeCaptchaResult. The backend sends the verified client address (with a trusted IP source) or else the direct peer address, which behind a proxy is the proxy's; verify that the actual network topology works. The verification result carries no hostname, so the console's domain settings are the hostname control. Reload the browser when changing region.

[Quick start](https://cloud.tencent.com/document/product/1110/36839) · [Web integration](https://cloud.tencent.com/document/product/1110/36841) · [Verification API](https://cloud.tencent.com/document/product/1110/36926) · [CAM and verification](https://cloud.tencent.com/document/product/1110/75489) · [International Web](https://www.tencentcloud.com/document/product/1159/49680) · [International API](https://www.tencentcloud.com/document/api/1159/50367).

## GeeTest GT4

1. Follow the [GT4 getting-started guide](https://docs.geetest.com/gt4/overview/guide/beginner), complete registration and any applicable approval.
2. In the product console create a Web business scenario using the fourth-generation CAPTCHA.
3. Configure the appropriate policy and domains. Open deployment configuration/check to obtain that scenario's captcha_id and captcha_key.
4. Enter the matching pair. Do not use GT3 credentials or keys from another scenario.

| Console field | Extension field |
| --- | --- |
| captcha_id | GEETEST_ID |
| captcha_key (private) | GEETEST_KEY |

The backend uses the GT4 validation API and computes the HMAC-SHA256 sign_token using captcha_key. The validation result carries no hostname; the scenario's domain configuration is the hostname control. [GT4 integration handbook](https://docs.geetest.com/gt4/handbook/) · [Server integration](https://docs.geetest.com/gt4/deploy/server/).

## Login hostnames and several domains

**Use one HTTPS login domain per deployment** and set it as the host's `PUBLIC_ORIGIN`. The CAPTCHA allowlists, cookies and sessions, origin checks, certificate, reverse proxy and any troubleshooting then all refer to one name. This is a recommendation, not a restriction: several domains keep working (leave `PUBLIC_ORIGIN` empty), and the extension never removes a domain or redirects visitors to another one.

With several domains, **every login domain must be allowed by every commercial CAPTCHA you enable** and be listed in that provider's hostname field:

| Provider | Hostname field | Rule in the vendor's console | Vendor reports a trustworthy hostname |
| --- | --- | --- | --- |
| Turnstile | `TURNSTILE_HOSTNAME` (required) | Hostname Management; a name covers its subdomains, no wildcards | Yes, checked every time |
| reCAPTCHA | `RECAPTCHA_HOSTNAME` (required) | The key's domain list; a domain covers its subdomains | Yes, checked every time |
| hCaptcha | `HCAPTCHA_HOSTNAME` (optional) | The site's allowed domains | No. hCaptcha documents the value as browser-derived and not for authentication |
| Tencent | `TENCENT_HOSTNAME` (optional) | The application's domain settings | No, the result has no hostname |
| GeeTest GT4 | `GEETEST_HOSTNAME` (optional) | The CAPTCHA ID's domain settings | No, the result has no hostname |

- Each field takes up to 16 hostnames, separated by commas or spaces, for example `login.example.com, ssh.example.com`: names only, without a scheme, port, path or wildcard. List every login domain here even where the vendor allows a parent domain.
- An empty optional field means the hostname of `PUBLIC_ORIGIN`. With neither, the extension cannot tell whether a hostname is allowed: the CAPTCHA is shown and the vendor's own restriction decides, but **no fallback CAPTCHA is offered**.
- "Login hostnames" on the console's CAPTCHA page shows the hostname in your browser's address bar, the canonical one, what is expected of each provider and whether a real verification has confirmed it. The extension cannot read a vendor's allowlist, and a domain found in Nginx is not evidence of authorization. The hostname in use comes from the browser, because many proxies pass on a different `Host`; it says nothing about how the proxy is set up.

### A hostname mismatch is not an outage

Where the hostname in use is missing from an enabled provider's list, no challenge is issued on it and no required step is dropped. The visitor is told to use the correct login domain or contact the administrator.

None of these ever counts as an outage or leads to the fallback character CAPTCHA: a hostname that does not match or is not authorized, an invalid site or secret key, a wrong API configuration, an SDK error caused by a domain restriction, a visitor's network, a wrong answer, a rejected or expired token, repeated failures or refreshes, vendor rate limiting, overload of this server, and any error that is not recognized. Even during a real outage, a hostname that is not authorized (or cannot be judged) gets no fallback. A provider's step is replaced only when this server's own probes confirm the outage repeatedly, the administrator has turned the fallback on, and the hostname is an expected one (Turnstile, reCAPTCHA and hCaptcha; never Tencent or GeeTest).

Challenges and receipts are bound to the origin (scheme, hostname, port) and the visitor address they were issued for: what is solved on one domain is not valid on another.

### Moving from an earlier release

- One domain, or `PUBLIC_ORIGIN` set: nothing to do.
- Several domains: allow each login domain in every vendor's console, then list them in the fields above and save. Turnstile and reCAPTCHA used to take one hostname, so other domains could never pass; they now take a list.
- hCaptcha with the fallback turned on but no `PUBLIC_ORIGIN`: from v0.14.1 set `HCAPTCHA_HOSTNAME`, or an hCaptcha outage no longer brings a fallback CAPTCHA. Signing in is not affected.
- A wrong list that shuts out every login domain: stop the service on the host and remove the wrong `*_HOSTNAME` variable; if it was saved in the console, use a recovery code or restore a backup (see the [installation guide](install.md)). After saving, the console warns at once when the domain it is open on is not listed: correct it before you sign out.

### What real tests are still needed

The automated tests use simulated vendor answers. They cover the rules above, not a vendor account: the allowlist in the vendor's console, what its SDK really reports on another domain, and the account itself can only be checked with your own keys on your own domain.

## What ends when

Three clocks are easy to confuse. The first two belong to the vendor, the third to this server.

| | What it is | Who decides |
| --- | --- | --- |
| Challenge | how long a widget waits for the visitor | the vendor; the widget renews itself or says so |
| Token | how long the vendor accepts the result: 2 minutes for reCAPTCHA and hCaptcha, 5 for Turnstile | the vendor; this server sends it at once and only once |
| Verification | how long the accepted result counts for the sign-in | `CAPTCHA_VALIDITY_SECONDS`, 120 seconds by default, the same for every provider |

Tencent's widget never shows that its result got old, which made it look valid for longer than the others; the login page now shows this server's clock for every provider ([CAPTCHA validity and retry](install.md#captcha-validity-and-retry)).

## What a failure means

The sign-in page and the console's test name the cause where the vendor says it, and separate a setting that is wrong from a service that is not reachable. A widget that is merely displayed is not a success: only the vendor's answer to this server is. The console also says what it can see: the control of GeeTest and Tencent, but for Turnstile, hCaptcha and reCAPTCHA only that their frame is on the page. A page cannot read another site's frame, which may show an error of the provider's own; look at it.

| Shown | Meaning and remedy |
|:---|:---|
| Turnstile: the secret key is not accepted | Cloudflare answers HTTP 400 `invalid-input-secret`. Copy the secret key that belongs to this site key again. This is a setting, not an outage |
| GeeTest offers no challenge | Its script switched to an offline mode, which looks ready and accepts everything. The page refuses it. Check the CAPTCHA ID, the domain list of that ID, and that the visitor can reach `gcaptcha4.gsensebot.com` and `gcaptcha4.geetest.com` |
| Tencent 1002 | Tencent documents it as "call to the show method times out" ([error codes](https://www.tencentcloud.com/document/product/1159/49680)) and names no cause: neither the network nor the key is proved wrong by it. The attempt has ended: its result is no longer accepted and its widget is removed, also when its script brings it only within the following five minutes; after that nothing of the attempt is kept. A retry starts a new one with a new challenge. If it keeps happening, compare another browser and network, and check that the visitor reaches Tencent's servers of the configured region |
| Tencent 1006 | Tencent could not deliver the widget's configuration. It names several possible causes: the network, an account in arrears or a disabled application, or AppId encryption switched on. A retry is worth it once; if it stays, check the CaptchaAppId, the domains it allows, the balance and the encryption setting |
| The widget did not appear | The provider's script loaded, but nothing to verify with appeared in the 30 seconds after that, counted while the page is in view and whatever the script said about itself. Retry; then check browser extensions, the network and the site key's domains |

## Configure and test in CAPTCHA Plus

1. Configure CAPTCHA_SETTINGS_DIR as a private persistent host directory, enable host authentication, sign in and open /captcha-settings/ (include BASE_PATH if set).
2. Enter provider fields in the corresponding expandable panel. Saved secrets are not returned to the browser; leave blank to keep or explicitly clear them.
3. Check configuration validates required fields and formats, not a real vendor response. Save, then use **Test saved CAPTCHA**: a commercial provider opens in a test window on the same domain, and the console shows which stage passed ([The security console](install.md#the-security-console)).
4. In an isolated test instance, select one provider, save. Verify real HTTPS login, invalid/expired/replayed proofs, and normal session creation before enabling it in production.
5. Back up settings.sqlite and settings.key as a unit while stopped, keep host recovery access, then configure the production instance. All selected providers are mandatory. Saving takes effect immediately for new logins.

See [environment options](../.env.example). Persisted settings override the environment defaults. Vendor scripts run in the public login document, so trust the provider. A successful client callback alone does not grant access, and provider failures do not automatically bypass verification.

If nobody can sign in after a change, run `electerm-captcha recover-captcha` on the host: it replaces the sign-in CAPTCHA and keeps everything else ([No usable sign-in CAPTCHA](install.md#no-usable-sign-in-captcha)). A provider can also be [switched on or off from the host](install.md#sign-in-captchas-from-the-command-line), for a limited time if you like. When the settings themselves are damaged, restore a [backup](install.md#backup-and-recovery). Never remove authentication or delete the encryption key on a public instance. See the [installation and recovery guide](../README_en.md).
