#!/usr/bin/env bash
# Root setup inside the disposable systemd container.
# The deployer account is an ordinary administrator: sudo with a password,
# nothing cached across terminals (sudo-rs supports only per-session
# credentials). Installers run on a pseudo-terminal where answer.py types
# the password at sudo's prompt; scenario setup uses lib.sh admin.
set -euo pipefail
: "${CI_ADMIN_PASSWORD:=}"

echo "deployer:${CI_ADMIN_PASSWORD:-$(cat /proc/sys/kernel/random/uuid)}" | chpasswd
cat > /etc/sudoers.d/90-ci-admin <<'EOF'
deployer ALL=(ALL:ALL) ALL
EOF
chmod 0440 /etc/sudoers.d/90-ci-admin
visudo -c >/dev/null
# RHEL and some Ubuntu images let only root look into this directory, Debian
# lets everyone. The panel images cover the closed one.
if [ -d /www/server ]; then chmod 0750 /etc/sudoers.d; fi

cp -a /host-src /home/deployer/electerm-web
rm -rf /home/deployer/electerm-web/config.js /home/deployer/electerm-web/.env
chown -R deployer:deployer /home/deployer/electerm-web
su deployer -c 'git config --global --add safe.directory /src && git config --global --add safe.directory /src/.git && git clone -q /src /home/deployer/captcha-plus-src'
echo "container ready: $(node --version), $(sudo --version | head -1), $(nginx -v 2>&1)"
