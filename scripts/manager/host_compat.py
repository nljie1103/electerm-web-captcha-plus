"""What the installers rely on in Electerm Web beyond its extension contract.

Mirrors host-compat.js; test/host-compat.test.js checks both against every
pinned host.
"""

# Files that identify a source installation this extension can be added to.
BROWSER_AUTH = 'src/app/lib/browser-auth.js'
EXTENSIONS = 'src/app/lib/extensions.js'
APP_ENTRY = 'src/app/app.js'
SERVER = 'src/app/server/server.js'
# extensions.js must load login extensions through this function.
LOGIN_HOOK = 'getLoginExtension'
# Where the official Docker image keeps the host.
CONTAINER_HOST = '/app/electerm-web'
