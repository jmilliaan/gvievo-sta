#!/bin/bash
# HMI kiosk: the X session shown on the HDMI-1 touch/monitor screen. Started by startx from ~/.bash_profile after
# tty1 autologins as gvipc-evo-sta (see deploy/install-hmi.sh). It shows the station page full screen and nothing else.
# HDMI-2 exists on the PC but is not used, so it is switched off.
# To leave the kiosk from a keyboard: Ctrl+Alt+F2 for a text console, or `pkill -f hmi-kiosk.sh` over SSH.

URL="http://127.0.0.1:8080"

# Screen never blanks or sleeps.
xset s off
xset s noblank
xset -dpms

# Use HDMI-1 only. Under the modesetting driver the X names are HDMI-1/HDMI-2; match loosely in case a driver
# names them HDMI-A-1/HDMI1.
OUT1=$(xrandr | awk '/^HDMI-?A?-?1 /{print $1; exit}')
OUT2=$(xrandr | awk '/^HDMI-?A?-?2 /{print $1; exit}')
[ -n "$OUT2" ] && xrandr --output "$OUT2" --off
[ -n "$OUT1" ] && xrandr --output "$OUT1" --auto --primary

# A window manager so Chromium's kiosk window really fills the screen; hide the mouse pointer when idle.
openbox &
unclutter -idle 1 -root &

# Wait for the station's web server (the service can take a few seconds after boot).
until curl -s -o /dev/null "$URL"; do sleep 2; done

# Keep the browser up: if it is closed or crashes, open it again.
while true; do
    chromium --kiosk --incognito "$URL" \
        --noerrdialogs --disable-infobars --disable-session-crashed-bubble \
        --disable-translate --disable-features=Translate \
        --disable-pinch --overscroll-history-navigation=0 \
        --password-store=basic --check-for-update-interval=31536000 \
        >/dev/null 2>&1
    sleep 3
done
