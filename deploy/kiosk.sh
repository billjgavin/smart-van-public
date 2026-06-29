#!/usr/bin/env bash
# Launch the smart-van dashboard fullscreen on the Waveshare screen, in portrait.
#
# Runs inside the Orin's GNOME/X11 session. Bring-up facts discovered
# 2026-06-15 that this script encodes:
#   - JetPack boots GNOME on X11 (Wayland disabled); the screen is output DP-1.
#   - Snap apps (chromium) crash on the Jetson's non-functional selinuxfs stub,
#     so it must be unmounted first — done at boot by van-selinuxfs.service
#     (root, no sudo here so the kiosk can autostart unattended).
#   - "WaveShare WS170120" is the touchscreen; its coordinate-transformation
#     matrix has to match the display rotation or taps are 90 degrees off.
#
# Boot autostart (U8h): installed as ~/.config/autostart/van-kiosk.desktop in
# the autologin GNOME session — see deploy/README.md.
# Usage (on the Orin console):   deploy/kiosk.sh
# Usage (over SSH, persistent):  setsid deploy/kiosk.sh >/tmp/kiosk.log 2>&1 &
set -euo pipefail

URL="${VAN_KIOSK_URL:-http://localhost:8000/van}"
OUTPUT="${VAN_KIOSK_OUTPUT:-DP-1}"
ROTATE="${VAN_KIOSK_ROTATE:-left}"            # 'left' = portrait, as the screen is mounted
TOUCH="${VAN_KIOSK_TOUCH:-WaveShare WS170120}"

# Attach to the GNOME X session (under autologin DISPLAY is set for us; the
# defaults cover a manual/SSH launch into bill's gdm-managed X server).
export DISPLAY="${DISPLAY:-:1}"
export XAUTHORITY="${XAUTHORITY:-/run/user/1000/gdm/Xauthority}"

# selinuxfs is unmounted at boot by van-selinuxfs.service. If it is somehow
# still mounted and we are not root, warn rather than block on a sudo prompt —
# an unattended kiosk must never wait for input.
if mount | grep -q '/sys/fs/selinux'; then
  umount /sys/fs/selinux 2>/dev/null \
    || echo "warn: /sys/fs/selinux mounted and not root; chromium may crash" >&2
fi

# Wait for van-web to be serving so the kiosk does not race it at boot and
# land on a connection-refused page.
for _ in $(seq 1 30); do
  curl -fsS -o /dev/null "$URL" && break
  sleep 1
done

# Display rotation + matching touch transform.
xrandr --output "$OUTPUT" --rotate "$ROTATE"
case "$ROTATE" in
  left)     M="0 -1 1 1 0 0 0 0 1" ;;
  right)    M="0 1 0 -1 0 1 0 0 1" ;;
  inverted) M="-1 0 1 0 -1 1 0 0 1" ;;
  *)        M="1 0 0 0 1 0 0 0 1" ;;
esac
xinput set-prop "$TOUCH" "Coordinate Transformation Matrix" $M 2>/dev/null \
  || echo "warn: touch device '$TOUCH' not found; skipping touch rotation" >&2

# Replace any running kiosk instance.
pkill -f "[c]hromium .*--kiosk" 2>/dev/null || true
sleep 1

exec chromium --kiosk "$URL" \
  --no-first-run --noerrdialogs --disable-session-crashed-bubble \
  --disable-infobars --disable-translate \
  --check-for-update-interval=31536000 --password-store=basic
