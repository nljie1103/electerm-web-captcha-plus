"""Fixed failure codes for host jobs (online update and proxy repair).

A code names what failed, never where or with which values: no paths,
hostnames, command output or secrets. The console translates each code;
settings/job-errors.js must list exactly the same codes (checked by tests).
"""

from contextlib import contextmanager

CODES = frozenset(
    {
        # Shared
        'invalid-request',
        'interrupted',
        'installer-busy',
        'unexpected',
        # Online update
        'release-unavailable',
        'not-newest-stable',
        'backup-failed',
        'download-failed',
        'version-mismatch',
        'install-failed',
        'health-check-failed',
        'service-inactive',
        'release-integrity',
        'release-signature',
        'extension-missing',
        'update-not-authorized',
        # Proxy repair
        'repair-not-authorized',
        'repair-plan-invalid',
        'repair-expired',
        'repair-consumed',
        'host-config-changed',
        'helper-check-failed',
        'helper-apply-failed',
        'env-update-failed',
        'service-restart-failed',
        'proxy-proof-failed',
        # The end-to-end check, before an answer: no connection to Nginx, or
        # no TLS session.
        'proof-connect-failed',
        'proof-tls-failed',
        'proof-timeout',
        # It answered with 429 or a server error, which proves nothing; or it
        # gave both visitors of the check the proof.
        'proof-http-error',
        'proof-not-distinct',
        'rollback-incomplete',
        # Root helper (protocol 2); printed by proxy-root.py
        'helper-upgrade-required',
        'helper-busy',
        'helper-plan-invalid',
        'helper-failed',
        'nginx-unavailable',
        'nginx-tree-untrusted',
        'nginx-tree-unsupported',
        'nginx-site-changed',
        'nginx-route-missing',
        'nginx-route-shadowed',
        'nginx-route-unsupported',
        'nginx-real-ip-unsafe',
        'nginx-test-failed',
        'repair-pending',
        'site-edited',
    }
)

# Exit statuses install.py uses so the worker can tell these apart.
EXIT_INSTALLER_BUSY = 3
EXIT_HEALTH_CHECK = 4


class JobError(Exception):
    def __init__(self, code):
        if code not in CODES:
            raise ValueError('Unknown job error code')
        super().__init__(code)
        self.code = code


@contextmanager
def failing_as(code):
    """Report any failure inside the block as `code`.

    A JobError keeps its own code, and so does any exception that already
    carries a known fixed code (for example a root helper refusal).
    """
    try:
        yield
    except JobError:
        raise
    except Exception as exc:
        own = getattr(exc, 'code', None)
        raise JobError(own if own in CODES else code) from exc
