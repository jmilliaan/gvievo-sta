#!/bin/bash
# One-time setup of the HMI kiosk on this PC. Run as: sudo bash deploy/install-hmi.sh
# - installs a bare X server, openbox and unclutter (no desktop environment)
# - autologins gvipc-evo-sta on tty1, whose ~/.bash_profile then runs startx -> deploy/hmi-kiosk.sh
# Undo: sudo rm -r /etc/systemd/system/getty@tty1.service.d/autologin.conf && sudo systemctl daemon-reload,
#       and remove the startx block from ~/.bash_profile.
set -e
USER_NAME=gvipc-evo-sta

apt-get update
apt-get install -y --no-install-recommends \
    xserver-xorg-core xserver-xorg-input-libinput xserver-xorg-legacy xinit x11-xserver-utils \
    openbox unclutter

mkdir -p /etc/systemd/system/getty@tty1.service.d
cat > /etc/systemd/system/getty@tty1.service.d/autologin.conf <<EOF
[Service]
ExecStart=
ExecStart=-/sbin/agetty --autologin $USER_NAME --noclear %I \$TERM
EOF

# Allow the console user to start X.
cat > /etc/X11/Xwrapper.config <<EOF
allowed_users=console
needs_root_rights=yes
EOF

systemctl daemon-reload
systemctl enable getty@tty1.service
echo "Done. Reboot to start the kiosk: sudo reboot"
