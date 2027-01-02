"""When the real client address was last proved end to end, and for what.

A repair, or "Detect and Verify" in the terminal, sends real HTTPS requests
through each site (nginx_route.verify_domains). What that proved is kept
here, bound to the proxy trust it was proved for: once the trust changes the
record no longer counts. Without a matching record the state is
"configured", never "verified". Nothing secret is stored: a digest of the
trust, the domains, where Nginx listens for each and times.

Five things are kept apart, because each may be true without the others:

  repair    the last repair, something of the past: when, from where, how it
            ended, also when it failed and was undone
  full      the last time every domain in question was proved in one go, with
            the domains it was true for; a check that could prove only some
            of them does not touch it
  verified, refused, unanswered   what is known of each domain
  last      what the last check or repair found by itself: when, and which
            domains it left open and why, also those that stay with the
            verified ones because an earlier check had proved them. So every
            check makes another record, and what the host service saw before
            it counts no longer (update-agent.py). Records without this cannot
            tell that the last check of such a domain had no result
  restored  the original configuration was put back; nothing else counts then

The record says what was proved then. Nginx may have changed since, for
example because a panel wrote the site again, so whoever shows a state asks
again (current): the whole proof, once and without waiting, for each domain.
These are ordinary HTTPS requests to this host's own Nginx, which change
nothing and need no permission, also where the site files cannot be read.
Only a proof that holds now is shown as "verified", and half of one is none:
the visitor it names got it, but whether others are told apart is what the
second request says. A site that gives no answer to one of them proves
nothing, for or against.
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


# proof_check: Nginx did not answer for the domain, which says nothing about
# the proof.
UNANSWERED = ('proof-connect-failed', 'proof-tls-failed', 'proof-timeout')
# proof_check: both visitors got the proof, so they were not told apart.
NOT_DISTINCT = 'proof-not-distinct'
# The site answered, and the check did not pass: what a repair is for.
NOT_PROVED = ('proxy-proof-failed', NOT_DISTINCT)


def unusable(status):
    """Whether this HTTP status says nothing about the proof: 429 is a rate
    limit, and with 500 to 599 some server on the way failed."""
    return status is not None and (status == 429 or 500 <= status <= 599)


def silence(exc):
    """Why a failed proof says nothing about the site ('proof-timeout',
    'http-500'), or None when the site did answer, without the proof."""
    if unusable(exc.status):
        return f'http-{exc.status}'
    return exc.code if exc.code in UNANSWERED else None


def save(directory, trust, result, by):
    """result is verify_domains's, or diagnosis.prove's, which also has
    'unanswered': domains nothing could be learned about. by: 'terminal' or
    'console', whose repair it was, or 'check'. Never fails the repair it
    reports on."""
    now = int(time.time())
    record = {
        'version': 1,
        'at': now,
        'by': by,
        'trust': digest(trust),
        'verified': list(result['verified']),
        'refused': [list(item) for item in result['refused']],
        'unanswered': list(result.get('unanswered') or ()),
        'targets': result.get('targets') or {},
    }
    previous = load(directory) or {}
    same = previous if previous.get('trust') == record['trust'] else {}
    complete = bool(record['verified']) and not record['refused'] and not record['unanswered']
    if by == 'check':
        if last_repair(previous):
            record['repair'] = last_repair(previous)
        complete = keep_proved(record, same) and complete
    else:
        record['repair'] = {
            'at': now,
            'by': by,
            'result': 'partial' if record['refused'] else 'completed',
        }
    record['full'] = {'at': now, 'domains': record['verified']} if complete else full(same)
    silent = result.get('silent') or {}
    left = [(d, silent.get(d)) for d in result.get('unanswered') or ()]
    record['last'] = {'at': now, 'open': [list(item) for item in (*result['refused'], *left)]}
    write(directory, record)
    return record


def keep_proved(record, previous):
    """What was proved before stays on record, with the time of that proof,
    when a check cannot prove it again. That is history, not what holds now:
    whether the site lost the proof or only gives no answer is asked anew, by
    the whole proof, wherever a state is shown (current). A domain that was
    never proved and gives no answer is not one a repair left out either. True
    when nothing had to be kept."""
    proved = previous.get('verified') or ()
    again = [d for d, code in record['refused'] if code in NOT_PROVED]
    kept = [d for d in (*again, *record['unanswered']) if d in proved]
    if not kept:
        return True
    record['unanswered'] = [d for d in record['unanswered'] if d not in kept]
    record['refused'] = [item for item in record['refused'] if item[0] not in kept]
    targets = previous.get('targets') or {}
    record['verified'] += kept
    record['targets'] = {**{d: targets[d] for d in kept if d in targets}, **record['targets']}
    record['at'] = previous['at']
    return False


def full(record):
    """{'at', 'domains'} of the last complete verification, or None. A record
    of an earlier release has one time for everything; it was that of a
    complete one only when nothing was left out of it."""
    if not record:
        return None
    if 'full' in record:
        found = record['full']
        good = isinstance(found, dict) and isinstance(found.get('at'), int)
        return found if good and isinstance(found.get('domains'), list) else None
    if record.get('verified') and not record.get('refused') and not record.get('unanswered'):
        return {'at': record['at'], 'domains': list(record['verified'])}
    return None


# Codes of a repair whose undo is not complete, or that found an earlier one's so
# (settings/host-job.js has the same list).
UNFINISHED = ('rollback-incomplete', 'repair-pending', 'site-edited')


def failed(directory, by, code, cause=None, sites=None, untouched=False):
    """A repair that began and was undone (or not, UNFINISHED).
    What earlier ones proved is left as it is: it is asked for again anyway.
    Next to one of UNFINISHED: cause, the code it failed with first, and sites,
    where the proof was before it (undo.known), for a later run to compare with.
    untouched: it ended before anything was changed."""
    record = load(directory) or {'version': 1}
    record['repair'] = {'at': int(time.time()), 'by': by, 'result': 'failed', 'code': code}
    if cause and cause != code:
        record['repair']['cause'] = cause
    if sites:
        record['repair']['sites'] = sites
    if untouched:
        record['repair']['untouched'] = True
    write(directory, record)


def unfinished_repair(record):
    """last_repair(), when its undo is not complete as far as is known, or None."""
    found = last_repair(record) or {}
    left = found.get('result') == 'failed' and found.get('code') in UNFINISHED
    return found if left and not found.get('settled') else None


def sites_before(directory):
    """{domain: where the proof was} before the repair that is unfinished, as far as
    it is on record: one that was interrupted could not note it."""
    found = (unfinished_repair(load(directory)) or {}).get('sites')
    return found if isinstance(found, dict) else {}


def unfinished(directory, code):
    """A later run could not complete the undo either, or not find out (code)."""
    later(directory, code if code in UNFINISHED else 'rollback-incomplete', True)


def undone(directory):
    """A later run completed the undo, and everything was found as before."""
    later(directory, None, False)


def settled(directory):
    """Nothing of it is left to undo, but something was edited since, so that it
    cannot be called undone; a new repair starts from what is there."""
    record = load(directory) or {'version': 1}
    if unfinished_repair(record):
        record['repair']['settled'] = True
        write(directory, record)


def later(directory, code, pending):
    """The repair keeps its date and its first reason. One that was interrupted
    before it could note anything has neither."""
    record = load(directory) or {'version': 1}
    before = unfinished_repair(record) or {'at': int(time.time()), 'by': None}
    cause = before.get('cause') or 'interrupted'
    record['repair'] = {
        'at': before['at'],
        'by': before.get('by'),
        'result': 'failed',
        'code': code if pending else cause,
    }
    if pending:
        record['repair'].update(cause=cause, sites=sites_before(directory))
    write(directory, record)


def restored(directory):
    """The original proxy configuration was put back: what was proved before is
    gone, and the console may say so. Without this mark a missing trust or
    record only means that nothing is known."""
    write(directory, {'version': 1, 'restored': {'at': int(time.time())}})


def write(directory, record):
    try:
        docker_host.atomic_private(directory / FILE, json.dumps(record))
    except OSError as exc:
        messages.say('Verification record not written:', type(exc).__name__, flush=True)


def last_repair(record):
    """{'at', 'by', 'result': 'completed', 'partial' or 'failed', 'code'} or
    None. Records of earlier releases name only the last proof; it was a
    repair's unless a check wrote it."""
    record = record or {}
    found = record.get('repair')
    if isinstance(found, dict) and isinstance(found.get('at'), int):
        return found
    if record.get('by') in ('terminal', 'console') and isinstance(record.get('at'), int):
        return {
            'at': record['at'],
            'by': record['by'],
            'result': 'partial' if record.get('refused') else 'completed',
        }
    return None


def load(directory):
    try:
        fd = os.open(directory / FILE, os.O_RDONLY | os.O_NOFOLLOW)
        with os.fdopen(fd, encoding='utf8') as f:
            data = json.loads(f.read(65536))
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict) or data.get('version') != 1:
        return None
    # Until v0.16.0 a check noted a site without an answer as one that failed.
    silent = [item[0] for item in left_out(data) if item[1] in UNANSWERED]
    if silent:
        data['refused'] = [item for item in left_out(data) if item[1] not in UNANSWERED]
        data['unanswered'] = [*(data.get('unanswered') or ()), *silent]
    return data


# One request of a look at a site; the menu waits for it.
SECONDS = 3
# A repair covers no more domains than this (proxy-root.py, MAX_SITES).
MOST = 16


def ask(domain, target, proved=True):
    """(what holds now, why): the whole proof, both visitors, asked once.

    'holds'    the one visitor it names got it, and another one did not
    'unknown'  one of the two requests had no usable answer, why: silence()'s
               reason; whatever the other one says, that is not a proof
    'lost'     the site answers without a valid proof, or gives it to everybody
               (why: NOT_DISTINCT), and passed before (proved)
    'left'     the same for a domain that never passed, why: the code"""
    from . import nginx_route

    try:
        target = {**nginx_route.DEFAULT_TARGET, **(target or {})}
        nginx_route.proof_check(domain, target, seconds=SECONDS, wait=0)
    except nginx_route.ProofFailed as exc:
        why = silence(exc)
        if why:
            return 'unknown', why
        if not proved:
            return 'left', exc.code
        return 'lost', NOT_DISTINCT if exc.code == NOT_DISTINCT else None
    except (common.InstallError, OSError, ValueError, TypeError, KeyError):
        return 'unknown', None
    return 'holds', None


def current(record, look=None, present=None):
    """[(domain, answer, why)] of every domain in question, each once.

    ask()'s answers, and:
      'left'       refused by the repair or the last check, why: the code
      'gone'       proved before, but no site leads here under this name now
      'unchecked'  its site is there now, and no repair or check knew it
    present: the domains whose sites lead to the deployment now, or None where
    Nginx cannot be read; the last two are only known where it can."""
    record = record or {}
    proved = [d for d in record.get('verified') or () if isinstance(d, str)]
    never = [d for d in record.get('unanswered') or () if isinstance(d, str) and d not in proved]
    if present is not None:
        never = [d for d in never if d in present]
    asked = [(d, True) for d in proved[:MOST]] + [(d, False) for d in never[:MOST]]
    targets = record.get('targets') or {}
    found = []
    if asked:
        with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
            answers = pool.map(lambda x: (look or ask)(x[0], targets.get(x[0]), x[1]), asked)
            found = [(d, *answer) for (d, _), answer in zip(asked, answers)]
    known = {d for d, _ in asked}
    if present is not None:
        found = [
            (d, 'gone', None) if d not in present and answer == 'lost' else (d, answer, why)
            for d, answer, why in found
        ]
    for domain, code in left_out(record):
        if domain not in known and (present is None or domain in present):
            known.add(domain)
            found.append((domain, 'left', code))
    found += [(d, 'unchecked', None) for d in present or () if d not in known][:MOST]
    return found


def now(trust, record, look=None, present=None):
    """(state, current()): what is true of all domains together. 'verified'
    and 'partial' (some were left out, are gone or were not checked) need a
    proof that holds now; 'stale' is a site that lost it, 'unconfirmed' one
    that gives no usable answer, 'failed' that no domain has the proof although
    its site answers."""
    then = state(trust, record)
    if then in ('direct', 'not-configured'):
        return then, []
    found = current(record if then != 'configured' else None, look, present)
    answers = {answer for _, answer, _ in found}
    if 'lost' in answers:
        return 'stale', found
    if 'holds' not in answers and 'left' in answers:
        return 'failed', found
    if 'unknown' in answers:
        return 'unconfirmed', found
    if 'holds' not in answers:
        return 'configured', found
    return 'partial' if answers - {'holds'} else 'verified', found


def report(trust, record, look=None, present=None):
    """What the host task service tells the console. 'state' says what the rest
    stands for:
      'in-force'    the record belongs to the present trust
      'restored'    the original configuration was put back on purpose
      'off'         no proxy is trusted, and nobody noted why
      'changed'     the trust is another one than the record was made for
      'unrecorded'  a proxy is trusted, and nothing was ever verified"""
    out = {
        'state': standing(trust, record),
        'at': (record or {}).get('at'),
        # An answer may be some minutes old (update-agent.py, PROOF_TTL_OK).
        'checked': int(time.time()),
        'full': full(record),
        'domains': [],
        'refused': [],
        # Whether every site in front of the deployment could be seen.
        'listed': present is not None,
        # The last repair failed before it changed anything.
        'untouched': bool((last_repair(record) or {}).get('untouched')),
    }
    if out['state'] == 'restored':
        out['at'] = record['restored']['at']
    if out['state'] == 'in-force':
        for domain, answer, why in current(record, look, present):
            if answer == 'left':
                out['refused'].append([domain, why])
            else:
                out['domains'].append([domain, answer, *([why] if why else [])])
    return out


def standing(trust, record):
    """report()'s state."""
    record = record or {}
    if (trust.get(proxy_config.KEYS[0]) or 'disabled') != 'trusted-proxy':
        mark = record.get('restored')
        return 'restored' if isinstance(mark, dict) and isinstance(mark.get('at'), int) else 'off'
    if not record.get('trust'):
        return 'unrecorded'
    return 'in-force' if record['trust'] == digest(trust) else 'changed'


def left_out(record):
    """[[domain, code]] that the last repair or check could not cover."""
    refused = (record or {}).get('refused') or ()
    return [
        list(item)
        for item in refused
        if isinstance(item, (list, tuple))
        and len(item) == 2
        and all(isinstance(part, str) for part in item)
    ][:MOST]


def state(trust, record):
    """What the record alone says: 'not-configured', 'direct', 'configured'
    (never checked, or the trust changed since), 'verified', 'partial' (some
    domains refused or silent), 'failed' (refused, and none verified) or
    'unconfirmed' (none verified, and none gave an answer)."""
    if (trust.get(proxy_config.KEYS[0]) or 'disabled') != 'trusted-proxy':
        return 'direct' if trust.get(proxy_config.KEYS[0]) == 'direct' else 'not-configured'
    if not record or record.get('trust') != digest(trust):
        return 'configured'
    if record.get('verified'):
        return 'partial' if record.get('refused') or record.get('unanswered') else 'verified'
    if record.get('refused'):
        return 'failed'
    return 'unconfirmed' if record.get('unanswered') else 'configured'
