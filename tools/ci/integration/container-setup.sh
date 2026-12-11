#!/usr/bin/env bash
# Root setup inside the disposable systemd container.
# The deployer account is an ordinary administrator: sudo with a password
# (the cached credential is shared across terminals so the scenario can
# answer prompts through a pseudo-terminal), as on a real host.
set -euo pipefail
: "${CI_ADMIN_PASSWORD:=}"

echo "deployer:${CI_ADMIN_PASSWORD:-$(cat /proc/sys/kernel/random/uuid)}" | chpasswd
cat > /etc/sudoers.d/90-ci-admin <<'EOF'
Defaults:deployer timestamp_type=global, timestamp_timeout=60
deployer ALL=(ALL:ALL) ALL
EOF
chmod 0440 /etc/sudoers.d/90-ci-admin
visudo -cq

cp -a /host-src /home/deployer/electerm-web
rm -rf /home/deployer/electerm-web/config.js /home/deployer/electerm-web/.env
chown -R deployer:deployer /home/deployer/electerm-web
su deployer -c 'git config --global --add safe.directory /src && git config --global --add safe.directory /src/.git && git clone -q /src /home/deployer/captcha-plus-src'
echo "container ready: $(node --version), $(sudo --version | head -1), $(nginx -v 2>&1)"
