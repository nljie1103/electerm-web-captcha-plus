"""Undoing a repair that failed, and what may be said of it afterwards.

Both repair jobs (web_job.py, docker_job.py) end here. "Rolled back" is said only of
what is found as it was before, never of an undo that merely reported no error.
Three ends are kept apart:

  nothing was changed   the repair stopped before the root helper was asked to
                        change anything
  rolled back           the sites, the proxy trust and the service were looked at
                        again, and everything is as before; that includes a change
                        the root helper refused, or undid by itself
  incomplete            something is not as before, or it could not be found out.
                        The journal stays, and the next run completes the undo

The first reason is never lost: it is the repair's reason in the first two cases,
and is printed and kept on record next to the third.
"""

from job_errors import CODES, JobError
from manager import common, messages

from . import root_helper, verification


class NotAsBefore(common.InstallError):
    """Something is found changed after an undo; the text is fixed."""


def require(found, message):
    if not found:
        raise NotAsBefore(message)


class Undo:
    """Every step is tried, whatever became of the others.

    left: what was not undone or not confirmed, in fixed words without paths or
    values. before: where the proof was before the repair, from known().
    """

    def __init__(self, before):
        self.before, self.left = before, []

    def step(self, action):
        try:
            action()
        except Exception as exc:
            self.left.append(words(exc))


def reason(exc):
    """The fixed code an exception carries, or None."""
    code = getattr(exc, 'code', None)
    return code if code in CODES else None


def words(exc):
    """What went wrong, without paths or values."""
    cause = exc.__cause__
    for found in (exc, cause):
        if isinstance(found, NotAsBefore):
            return messages.text(found)
    code = reason(exc)
    if code and (cause is None or reason(cause)):
        return code
    name = type(cause or exc).__name__
    return f'{code} ({name})' if code else name


def known(sites):
    """{domain: where its proof is, or why it is refused}, from survey_domains's
    answer, for every domain of which the helper said that."""
    found = {d: s['refused'] or (s['target'] or {}).get('proof') for d, s in (sites or {}).items()}
    return {domain: proof for domain, proof in found.items() if proof}


def require_sites(helper, before, admin=False, later_edits=False):
    """What the helper finds when it is asked again, not what the undo reported.

    Nothing may be pending, and the proof has to be in each site exactly where it
    was (before, from known()). A domain that is not named again is not as before:
    nothing is known of it. The helper of an earlier release never named any, and
    can only say whether something is pending. later_edits: False is returned for
    a site that is not as before, instead of an error.
    """
    found = root_helper.helper_finds(helper, admin)
    require(found['pending'] is False, 'The Nginx change is still there after the rollback')
    now = {s['domain']: s.get('refused') or s.get('proof') for s in found['sites'] or ()}
    same = all(now.get(domain) == proof for domain, proof in before.items())
    if not later_edits:
        require(
            all(domain in now for domain in before),
            'The root helper did not name every site again after the rollback',
        )
        require(same, 'The private proof is not where it was before the repair')
    return same


def conclude(directory, by, journal, exc, undo):
    """Keep on record how a failed repair ended, and its journal while something is
    left to do. undo: None when nothing had been changed. The caller raises exc
    again; an incomplete undo is raised here, with exc as its cause."""
    code = reason(exc) or 'interrupted'
    if undo and undo.left:
        verification.failed(directory, by, 'rollback-incomplete', cause=code, sites=undo.before)
        messages.say('Proxy repair rollback incomplete; inspect host logs and backups', flush=True)
        messages.say('First failure:', f'{code} ({type(exc).__name__})', flush=True)
        messages.say('Not undone or not confirmed:', '; '.join(undo.left), flush=True)
        if isinstance(exc, Exception):
            raise JobError('rollback-incomplete') from exc
        return
    verification.failed(directory, by, code, untouched=undo is None)
    # An earlier repair is pending: with a journal the next run completes it.
    if code != 'repair-pending':
        journal.unlink(missing_ok=True)


def recovered(directory, action):
    """Run a later undo of a repair that did not come to its end, and keep on record
    how that went. action returns
      'completed'  the repair had been kept
      'recovered'  everything was found as before it
      'settled'    nothing is left to undo, but something was edited since: what was
                   on record stays, and a new repair starts from what is there"""
    try:
        outcome = action()
    except Exception as exc:
        code = reason(exc)
        if code == 'installer-busy':
            # Another run holds the deployment, and the journal may be its own.
            raise
        verification.unfinished(directory, code)
        messages.say('Undoing the interrupted repair failed:', words(exc), flush=True)
        if code in (*verification.UNFINISHED, 'helper-upgrade-required'):
            raise JobError(code) from exc
        raise JobError('rollback-incomplete') from exc
    if outcome == 'recovered':
        verification.undone(directory)
    elif outcome == 'settled':
        verification.settled(directory)
    return outcome
