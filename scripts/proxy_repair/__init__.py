"""Proxy IP repair: the deployment-user side of the fixed Nginx repair.

The root helper (scripts/proxy-root.py with scripts/proxy_config.py) does the
privileged work; these modules authorize it, prepare its plan, run the web
repair job and recover from an interrupted one. Like scripts/manager/, the
modules import each other, not their names.
"""
