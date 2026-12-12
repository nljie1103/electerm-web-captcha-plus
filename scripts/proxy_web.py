"""Names that update agents of v0.7.5 and earlier import after an online update.

Such an agent keeps running the previous release's code until it restarts
itself, and imports these lazily from the files the update just installed.
Current code imports scripts/proxy_repair/ directly. Keep these names and
their signatures (see "Code style and structure" in AGENTS.md).
"""

from proxy_config import root_owned
from proxy_repair.repair_plan import read_plan
from proxy_repair.root_helper import helper_for, helper_state
from proxy_repair.web_job import recover_repair, repair_job

__all__ = ['helper_for', 'helper_state', 'read_plan', 'recover_repair', 'repair_job', 'root_owned']
