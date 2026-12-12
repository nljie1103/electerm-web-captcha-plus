"""Host management shared by the installer, provisioning, the update agent and proxy repair.

Modules are imported, not their names (``common.run(...)``), so a test that
patches ``common.run`` patches it for every caller.
"""
