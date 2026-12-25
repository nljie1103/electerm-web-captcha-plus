"""When the real client address was last proved end to end, and for what.

A repair, or "Detect and Verify" in the terminal, sends real HTTPS requests
through each site (nginx_route.verify_domains). What that proved is kept
here, bound to the proxy trust it was proved for: once the trust changes the
record no longer counts. Without a matching record the state is
"configured", never "verified". Nothing secret is stored: a digest of the
trust, the domains and a time.
"""

import hashlib
import json
import os
import time

import proxy_config
from manager import docker_host, messages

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
