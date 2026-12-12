"""Detect the Electerm Web host and check its prerequisites."""

import json
import shutil
import subprocess
from pathlib import Path

from . import common, host_compat


def host_ok(path):
    try:
        return (
            json.loads((path / 'package.json').read_text())['name'] == 'electerm-web'
            and (path / host_compat.BROWSER_AUTH).is_file()
            and host_compat.LOGIN_HOOK in (path / host_compat.EXTENSIONS).read_text()
        )
    except (OSError, KeyError, ValueError):
        return False


def detect_host(explicit):
    if explicit:
        host = Path(explicit).expanduser().resolve()
        common.require(
            host_ok(host), 'Not a compatible Electerm Web source directory: ' + str(host)
        )
        return host
    candidates = {
        p.resolve()
        for p in (
            Path.cwd(),
            Path.cwd() / 'electerm-web',
            Path.home() / 'electerm-web',
            common.ROOT.parent / 'electerm-web',
            Path('/opt/electerm-web'),
            Path('/app/electerm-web'),
        )
        if host_ok(p)
    }
    common.require(
        len(candidates) == 1,
        'Cannot uniquely detect Electerm Web. Specify --host /path/to/electerm-web.',
    )
    return candidates.pop()


def check_node():
    major = int(
        common.run('node', '-p', 'process.versions.node.split(".")[0]', capture=True).strip()
    )
    common.require(major >= 24, 'Node.js 24 or newer is required for source installation.')
    common.require(shutil.which('npm'), 'npm is required.')


def check_source_auth(host, external):
    if external:
        return
    # Parse dotenv without executing it or printing credentials.
    code = """const fs=require('node:fs'),u=require('node:util');
const f=process.argv[1], e={...(fs.existsSync(f)?u.parseEnv(fs.readFileSync(f,'utf8')):{}),...process.env};
if(e.PUBLIC_ORIGIN){try{const url=new URL(e.PUBLIC_ORIGIN);if(url.protocol!=='https:'||url.origin!==e.PUBLIC_ORIGIN)process.exit(2);}catch{process.exit(2);}}
process.exit(['1','true'].includes(e.ENABLE_AUTH)&&!!e.SERVER_PASS?.trim()?0:1);"""
    result = subprocess.run(['node', '-e', code, str(host / '.env')])
    common.require(
        result.returncode != 2,
        'PUBLIC_ORIGIN must be empty or a canonical HTTPS origin without a path or trailing slash.',
    )
    common.require(
        result.returncode == 0,
        'Set ENABLE_AUTH=1 and SERVER_PASS in host .env, or use --auth-configured for externally supplied settings.',
    )
