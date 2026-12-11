# Disposable Debian host with systemd as PID 1, sudo and Nginx for real
# integration tests. Never a deployment image. Built and run only by run.sh.
FROM node:24-bookworm@sha256:2eff7bfe375e165896a9398f15ec98647a1882909c9fb31fca16dd3e1dfe3624

RUN apt-get update \
 && apt-get install -y --no-install-recommends systemd systemd-sysv dbus sudo nginx openssl \
 && rm -rf /var/lib/apt/lists/* \
 && rm -f /etc/nginx/sites-enabled/default \
 && systemctl mask getty.target console-getty.service systemd-firstboot.service \
 && useradd --create-home --shell /bin/bash deployer

ENV container=docker
STOPSIGNAL SIGRTMIN+3
CMD ["/lib/systemd/systemd"]
