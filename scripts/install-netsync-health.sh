#!/bin/sh
# Installs netsync-health on a Linux server that NETsync reads over SNMP. Run as root, next to the netsync-health file.
set -eu
cd "$(dirname "$0")"
conf=/etc/snmp/snmpd.conf
[ -f "$conf" ] || { echo "snmpd is not set up here ($conf is missing)" >&2; exit 1; }
install -m 755 netsync-health /usr/local/sbin/netsync-health
cat >/etc/systemd/system/netsync-health.service <<'EOF'
[Unit]
Description=Server health for NETsync

[Service]
Type=oneshot
ExecStart=/usr/local/sbin/netsync-health
Nice=10
EOF
cat >/etc/systemd/system/netsync-health.timer <<'EOF'
[Unit]
Description=Server health for NETsync, every 10 minutes

[Timer]
OnBootSec=1min
OnUnitActiveSec=10min

[Install]
WantedBy=timers.target
EOF
systemctl daemon-reload
systemctl enable --now netsync-health.timer
systemctl start netsync-health.service
if ! grep -q '^extend netsync-health ' "$conf"; then
  cp -p "$conf" "$conf.before-netsync-health"
  echo 'extend netsync-health /bin/cat /run/netsync/health.txt' >>"$conf"
  systemctl restart snmpd
fi
echo "Installed. Now press Rediscover on this device in NETsync."
