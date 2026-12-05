#!/bin/sh
# Run on the TS-466C host. Keep the existing /dev/ttyACM0 Docker mapping.
set -eu
PATH="/share/ZFS530_DATA/.qpkg/container-station/bin:/sbin:/bin:/usr/sbin:/usr/bin:${PATH:-}"
export PATH
device=/dev/ttyACM0
container=voice-fxo
maintenance=${RD02_MAINTENANCE_FILE:-/run/voice-fxo-hotplug.pause}

usb_info() {
    [ -c "$device" ] || return 1
    usb=$(readlink -f /sys/class/tty/ttyACM0/device) || return 1
    while [ "$usb" != / ] && [ -n "$usb" ]; do
        if [ -r "$usb/idVendor" ] && [ -r "$usb/idProduct" ]; then
            vendor=$(cat "$usb/idVendor") || return 1
            product=$(cat "$usb/idProduct") || return 1
            serial=''
            if [ -r "$usb/serial" ]; then serial=$(cat "$usb/serial") || return 1; fi
            generation=$(cat "$usb/devnum") || return 1
            printf '%s|%s\n' "${usb##*/}:$vendor:$product:$serial" "$generation"
            return
        fi
        usb=${usb%/*}
    done
    return 1
}

if [ "${1:-}" = --identify ] && [ "$#" -eq 1 ]; then
    info=$(usb_info) || { echo 'No USB serial device at /dev/ttyACM0' >&2; exit 1; }
    printf '%s\n' "${info%|*}"
    exit 0
fi
service=no
if [ "${1:-}" = --service ]; then
    service=yes
    shift
fi
[ "$#" -eq 1 ] && [ -n "$1" ] || {
    echo "Usage: $0 --identify | [--service] USB_ID_FROM_IDENTIFY" >&2
    exit 2
}
expected=$1

status() {
    docker inspect --format '{{.State.Status}}' "$container"
}

mapping=$(docker inspect --format '{{range .HostConfig.Devices}}{{println .PathOnHost .PathInContainer}}{{end}}' "$container")
printf '%s\n' "$mapping" | grep -Fxq "$device $device" || {
    echo 'voice-fxo does not have the expected /dev/ttyACM0 mapping' >&2
    exit 1
}
previous=$(usb_info 2>/dev/null || true)
if [ "$service" = no ]; then
    if [ "$(status)" != running ]; then
        echo 'Start the working voice-fxo once before arming the watcher' >&2
        exit 1
    fi
    [ "${previous%|*}" = "$expected" ] || { echo 'USB identity does not match' >&2; exit 1; }
elif [ "${previous%|*}" != "$expected" ]; then
    # At boot the modem can be absent or enumerated later than Docker.
    previous=unavailable
fi
pending=no

while :; do
    sleep 1
    current=$(usb_info 2>/dev/null || true)
    if [ -e "$maintenance" ]; then
        if [ -n "$current" ] && [ "${current%|*}" = "$expected" ] && [ "$(status)" = running ]; then
            previous=$current
            pending=no
        fi
        continue
    fi
    if [ "$pending" = no ]; then
        # Same tty name can be assigned to a new USB enumeration.
        if [ "$current" = "$previous" ]; then continue; fi
        echo 'RD02 USB enumeration changed; stopping voice-fxo to release the old serial port.'
        state=$(status) || continue
        case "$state" in
            running|restarting) docker stop -t 2 "$container" >/dev/null || continue ;;
            exited|created) : ;;
            *) continue ;;
        esac
        pending=yes
    fi
    if [ -z "$current" ] || [ "${current%|*}" != "$expected" ]; then continue; fi
    # Require the same USB enumeration on two consecutive samples.
    sleep 1
    confirmed=$(usb_info 2>/dev/null || true)
    if [ "$confirmed" != "$current" ] || [ -e "$maintenance" ]; then continue; fi
    state=$(status) || continue
    case "$state" in
        exited|created)
            docker start "$container" >/dev/null || { sleep 5; continue; }
            echo 'RD02 returned on /dev/ttyACM0; voice-fxo started. Verify a fresh 8001 registration.'
            ;;
        running) : ;; # Container Station or an administrator already started it.
        *) continue ;;
    esac
    previous=$confirmed
    pending=no
done
