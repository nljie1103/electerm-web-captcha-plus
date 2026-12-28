"""When the real client address was last proved end to end, and for what.

A repair, or "Detect and Verify" in the terminal, sends real HTTPS requests
through each site (nginx_route.verify_domains). What that proved is kept
here, bound to the proxy trust it was proved for: once the trust changes the
record no longer counts. Without a matching record the state is
"configured", never "verified". Nothing secret is stored: a digest of the
trust, the domains, where Nginx listens for each and a time.

The record says what was proved then. Nginx may have changed since, for
example because a panel wrote the site again, so whoever shows a state asks
again (current): one ordinary HTTPS request per domain to this host's own
Nginx, which changes nothing and needs no permission, also where the site
files cannot be read. Only a proof that holds now is shown as "verified".
"""

import concurrent.futures
import hashlib
import json
import os
import time

import proxy_config
from manager import common, docker_host, messages

FILE = 'proxy-verification.json'


def digest(values):
    """Identifies the trust settings without revealing them (the token is random)."""
    text = '\0'.join(str(values.get(k) or '') for k in proxy_config.KEYS)
    return hashlib.sha256(('proxy-trust\0' + text).encode()).hexdigest()


def save(directory, trust, result, by):
    """result is verify_domains's. Never fails the repair it reports on."""
    record = {
        'version': 1,
        'at': int(time.time()),
        'by': by,
        'trust': digest(trust),
        'verified': list(result['verified']),
        'refused': [list(item) for item in result['refused']],
        'targets': result.get('targets') or {},
    }
    try:
        docker_host.atomic_private(directory / FILE, json.dumps(record))
    except OSError as exc:
        messages.say('Verification record not written:', type(exc).__name__, flush=True)
    return record


def load(directory):
    try:
        fd = os.open(directory / FILE, os.O_RDONLY | os.O_NOFOLLOW)
        with os.fdopen(fd, encoding='utf8') as f:
            data = json.loads(f.read(65536))
        return data if isinstance(data, dict) and data.get('version') == 1 else None
    except (OSError, ValueError):
        return None


# One look at one site; the menu waits for it.
SECONDS = 3
# A repair covers no more domains than this (proxy-root.py, MAX_SITES).
MOST = 16


def ask(domain, target):
    """'holds', 'lost' (the site answers without the private proof) or
    'unknown' (it does not answer), now."""
    from . import nginx_route

    try:
        status, _ = nginx_route.request(
            domain,
            {**nginx_route.DEFAULT_TARGET, **(target or {})},
            nginx_route.PROOF_PATH,
            headers=nginx_route.FORGED,
            seconds=SECONDS,
        )
    except (common.InstallError, OSError, ValueError, TypeError, KeyError):
        return 'unknown'
    # 502 to 504: Nginx reached no service; 429: its own rate limit. Neither
    # says anything about the proof.
    return 'holds' if status == 204 else 'unknown' if status in (429, 502, 503, 504) else 'lost'


def current(record, look=None):
    """[(domain, 'holds'|'lost'|'unknown')] of the domains proved before."""
    names = [d for d in (record or {}).get('verified') or () if isinstance(d, str)][:MOST]
    if not names:
        return []
    targets = record.get('targets') or {}
    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
        return list(zip(names, pool.map(lambda d: (look or ask)(d, targets.get(d)), names)))


def now(trust, record, look=None):
    """(state, [(domain, answer)]): state() with "verified" and "partial" only
    while the proof still holds; otherwise 'stale' (some site lost it) or
    'unconfirmed' (nothing lost, but a site does not answer)."""
    then = state(trust, record)
    if then not in ('verified', 'partial'):
        return then, []
    found = current(record, look)
    answers = {answer for _, answer in found}
    return 'stale' if 'lost' in answers else 'unconfirmed' if 'unknown' in answers else then, found


def report(trust, record, look=None):
    """What the host task service tells the console: None when no record
    belongs to the present trust (never repaired, or restored since)."""
    if state(trust, record) not in ('verified', 'partial'):
        return None
    return {
        'at': record['at'],
        # An answer may be some minutes old (update-agent.py, PROOF_TTL_OK).
        'checked': int(time.time()),
        'domains': [list(item) for item in current(record, look)],
        'refused': left_out(record),
    }


def left_out(record):
    """[[domain, code]] that the last repair or check could not cover."""
    refused = (record or {}).get('refused') or ()
    return [list(item) for item in refused if isinstance(item, (list, tuple)) and len(item) == 2][
        :MOST
    ]


def state(trust, record):
    """'not-configured', 'configured' (never proved, or changed since),
    'verified', 'partial' (some domains refused) or 'failed'."""
    if (trust.get(proxy_config.KEYS[0]) or 'disabled') != 'trusted-proxy':
        return 'direct' if trust.get(proxy_config.KEYS[0]) == 'direct' else 'not-configured'
    if not record or record.get('trust') != digest(trust):
        return 'configured'
    if not record.get('verified'):
        return 'failed'
    return 'partial' if record.get('refused') else 'verified'
