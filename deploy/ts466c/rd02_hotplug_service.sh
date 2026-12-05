#!/bin/sh
# Install and manage the RD02 watcher as part of the TS-466C release.
set -eu
PATH="/sbin:/bin:/usr/sbin:/usr/bin:${PATH:-}"
export PATH
umask 077

home=/etc/config/pstnxsip-rd02
service=$home/service.sh
watcher=$home/watcher.sh
pidfile=/run/pstnxsip-rd02.pid
log=/run/pstnxsip-rd02.log
cron=/etc/config/crontab
job="* * * * * /bin/sh $service start"

running() {
    [ -s "$pidfile" ] || return 1
    read -r pid < "$pidfile" || return 1
    case "$pid" in ''|*[!0-9]*|0|1) return 1 ;; esac
    {
        tr '\000' '\n' < "/proc/$pid/cmdline" |
            grep -Fx -e "$watcher" -e "$service" >/dev/null
    } 2>/dev/null
}

case "${1:-}" in
    install)
        [ "$#" -eq 2 ] && [ -r "$2" ] && [ -w "$cron" ]
        sh -n "$0"
        sh -n "$2"
        busybox --list | grep -Fxq start-stop-daemon
        if [ -s "$home/usb-id" ]; then
            read -r identity < "$home/usb-id"
        else
            identity=$(sh "$2" --identify)
        fi
        [ -n "$identity" ]
        if ! running && ps | grep -q '[/]tmp/rd02_hotplug_watch.sh'; then
            echo 'Stop the old foreground RD02 watcher before installing.' >&2
            exit 1
        fi
        mkdir -p "$home"
        reload=no
        if [ "$0" != "$service" ]; then
            cp "$0" "$service.new"
            mv -f "$service.new" "$service"
        fi
        if ! cmp -s "$2" "$watcher"; then
            cp "$2" "$watcher.new"
            mv -f "$watcher.new" "$watcher"
            reload=yes
        fi
        printf '%s\n' "$identity" > "$home/usb-id"
        if ! grep -Fxq "$job" "$cron"; then
            cp -p "$cron" "$home/crontab.before-install"
            printf '\n%s\n' "$job" >> "$cron"
            if ! crontab "$cron"; then
                cat "$home/crontab.before-install" > "$cron"
                crontab "$cron"
                exit 1
            fi
        fi
        if [ "$reload" = yes ] && running; then
            kill -TERM "$pid"
            for attempt in 1 2 3 4 5; do
                running || break
                sleep 1
            done
            if running; then echo 'Existing RD02 watcher did not stop' >&2; exit 1; fi
        fi
        : > "$home/enabled"
        sh "$service" start
        sleep 2
        sh "$service" status
        ;;
    start)
        [ -f "$home/enabled" ] || exit 0
        running && exit 0
        launch=/run/pstnxsip-rd02.launch
        mkdir "$launch" 2>/dev/null || exit 0
        trap 'rmdir "$launch"' 0
        running && exit 0
        busybox start-stop-daemon -S -b -m -p "$pidfile" -x /bin/sh -- "$service" run
        sleep 1
        ;;
    run)
        [ -f "$home/enabled" ] || exit 0
        read -r identity < "$home/usb-id"
        exec >> "$log" 2>&1
        printf '%s RD02 hotplug watcher started\n' "$(date)"
        exec /bin/sh "$watcher" --service "$identity"
        ;;
    disable)
        rm -f "$home/enabled"
        if running; then kill -TERM "$pid"; fi
        ;;
    enable)
        : > "$home/enabled"
        sh "$service" start
        ;;
    status)
        if [ ! -f "$home/enabled" ]; then
            echo 'RD02 hotplug service disabled'
        elif running; then
            echo "RD02 hotplug watcher running (PID $pid)"
        else
            echo "RD02 hotplug watcher not running; inspect $log" >&2
            exit 1
        fi
        ;;
    *)
        echo "Usage: $0 install PATH_TO_WATCHER | start | status | disable | enable" >&2
        exit 2
        ;;
esac
