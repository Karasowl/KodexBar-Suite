#!/usr/bin/env bash
# Runs inside the container of scripts/widget-preview.sh. Opens the widget in plasmoidviewer on a
# virtual screen and saves one picture of the panel, one of the popup and one after each click.
set -euo pipefail

here=/repo/scripts/widget-preview
log=/output/plasmoidviewer.log

if [ "${1:-}" != "--on-screen" ]; then
    export HOME=/tmp/home XDG_RUNTIME_DIR=/tmp/runtime
    export XDG_CURRENT_DESKTOP=KDE KDE_FULL_SESSION=true KDE_SESSION_VERSION=6
    export QT_QPA_PLATFORM=xcb QT_QUICK_CONTROLS_STYLE=org.kde.desktop QT_FORCE_STDERR_LOGGING=1
    export LIBGL_ALWAYS_SOFTWARE=1
    # The sample kodexbar-quotas goes first. The other commands are the real ones.
    export PATH="$here:/repo/packages/ai-cli-control:$PATH"
    mkdir -p "$HOME/.config"
    mkdir -p -m 700 "$XDG_RUNTIME_DIR"

    colors=BreezeDark icons=breeze-dark theme=breeze-dark
    if [ "${1:-}" = "--light" ]; then
        colors=BreezeLight icons=breeze theme=breeze-light
        shift
    fi
    cp "/usr/share/color-schemes/$colors.colors" "$HOME/.config/kdeglobals"
    printf '\n[Icons]\nTheme=%s\n' "$icons" >>"$HOME/.config/kdeglobals"

    kpackagetool6 --type Plasma/Applet --install "$here/panel" >/dev/null
    kpackagetool6 --type Plasma/Applet --install /repo/packages/kodexbar >/dev/null
    exec dbus-run-session -- xvfb-run -a -s "-screen 0 1280x800x24" bash "$0" --on-screen "$theme" "$@"
fi

theme="$2"
shift 2

plasmoidviewer -c org.kodexbar.preview.panel -a org.kde.plasma.kodexbar -f horizontal -l bottomedge \
    -x 0 -y 600 -s 1280x200 -t "$theme" >"$log" 2>&1 &
viewer=$!

windows() { xdotool search --onlyvisible --class plasmoidviewer 2>/dev/null | wc -l; }
wait_for_windows() {
    for _ in {1..60}; do
        [ "$(windows)" -ge "$1" ] && return
        kill -0 "$viewer" 2>/dev/null || break
        sleep 0.5
    done
    import -window root /output/failed.png || true
    tail -n 40 "$log" >&2
    exit 1
}
count=0
picture() {
    count=$((count + 1))
    sleep 3
    import -window root "/output/$count-$1.png"
}

wait_for_windows 1
picture panel
xdotool mousemove 40 622 click 1
wait_for_windows 2
picture popup
for point in "$@"; do
    xdotool mousemove "${point%,*}" "${point#*,}" click 1
    picture "click-$point"
done
kill "$viewer"

# Problems in the widget's own files, with their path in the repository.
problems="$(sed -n 's|.*/org\.kde\.plasma\.kodexbar/|packages/kodexbar/|p' "$log" | sort -u)"
if [ -n "$problems" ]; then
    printf 'The widget reported:\n%s\n' "$problems" >&2
    exit 1
fi
