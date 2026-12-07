#!/bin/sh
set -eu

usage() { echo 'Usage: pitwall island [--check | --build-only | --restart | --stop]'; }
error() { printf 'pitwall island: %s\n' "$*" >&2; exit 1; }
[ "$#" -le 1 ] || { usage >&2; exit 1; }
case ${1:-} in
    -h | --help) usage; exit 0 ;;
    '' | --check | --build-only | --restart | --stop) ;;
    *) usage >&2; exit 1 ;;
esac
mode=${1:-}

[ "$(uname -s)" = Darwin ] || error 'requires macOS 14 or newer.'
os=$(sw_vers -productVersion)
major=${os%%.*}
case $major in '' | *[!0-9]*) error 'could not determine the macOS version.' ;; esac
[ "$major" -ge 14 ] || error "requires macOS 14 or newer (found $os)."

cd -P -- "$(dirname "$0")"
bundle="$PWD/.build/Pitwall Island.app"
executable="$bundle/Contents/MacOS/PitwallIsland"
plist="$bundle/Contents/Info.plist"
pitwall="$(dirname "$PWD")/bin/pitwall"

check_toolchain() {
    swift_version=$(swift --version 2>/dev/null) || error 'install Xcode or the Command Line Tools with Swift 6 or newer to build Island.'
    printf '%s\n' "$swift_version" | grep -Eq 'Swift version ([6-9]|[0-9]{2,})\.' ||
        error 'select a Swift 6 or newer toolchain to build Island.'
}

running_pid() {
    ps -ax -o pid= -o comm= | ISLAND_EXECUTABLE="$executable" awk '
        { pid = $1; sub(/^[[:space:]]*[0-9]+[[:space:]]+/, ""); if ($0 == ENVIRON["ISLAND_EXECUTABLE"]) print pid }'
}

stop_app() {
    pid=$(running_pid)
    [ -n "$pid" ] || return 0
    case $pid in *[!0-9]*) error 'multiple Island processes are running; quit them before restarting.' ;; esac
    kill -TERM "$pid" 2>/dev/null || true
    attempts=0
    while kill -0 "$pid" 2>/dev/null; do
        [ "$attempts" -lt 40 ] || error 'Island is still running. Quit it and try again.'
        sleep .1
        attempts=$((attempts + 1))
    done
}

bundle_current() {
    [ -x "$executable" ] && [ -f "$plist" ] || return 1
    [ "$(/usr/libexec/PlistBuddy -c 'Print :PitwallCommand' "$plist" 2>/dev/null)" = "$pitwall" ] || return 1
    newer=$(find Sources Package.swift Info.plist run.sh -type f -newer "$executable" -print) || return 1
    [ -z "$newer" ]
}

build_app() (
    check_toolchain
    swift build --product PitwallIsland >&2
    build=$(swift build --show-bin-path)
    mkdir -p "$bundle/Contents/MacOS"
    stage=$(mktemp -d "$PWD/.build/island-stage.XXXXXX")
    trap 'rm "$stage/PitwallIsland" "$stage/Info.plist" 2>/dev/null || :; rmdir "$stage" 2>/dev/null || :' EXIT
    cp "$build/PitwallIsland" "$stage/PitwallIsland"
    cp Info.plist "$stage/Info.plist"
    plutil -insert PitwallCommand -string "$pitwall" "$stage/Info.plist"
    plutil -lint "$stage/Info.plist" >&2
    mv "$stage/PitwallIsland" "$executable"
    mv "$stage/Info.plist" "$plist"
)

case $mode in
    --check)
        if ! bundle_current; then check_toolchain; fi
        printf 'Pitwall Island is supported on macOS %s.\n' "$os"
        exit 0 ;;
    --stop) stop_app; exit 0 ;;
esac

if [ "$mode" = --build-only ]; then
    build_app
    printf '%s\n' "$bundle"
    exit 0
fi

if ! bundle_current; then
    build_app
    stop_app
elif [ "$mode" = --restart ]; then
    stop_app
fi

if [ -n "$(running_pid)" ]; then
    exec open "$bundle"
fi

open "$bundle" --env "TMUX=${TMUX:-}" --env "TMUX_TMPDIR=${TMUX_TMPDIR:-/tmp}" \
    --env "XDG_STATE_HOME=${XDG_STATE_HOME:-$HOME/.local/state}" \
    --env "XDG_CONFIG_HOME=${XDG_CONFIG_HOME:-$HOME/.config}" \
    --env "XDG_DATA_HOME=${XDG_DATA_HOME:-$HOME/.local/share}" \
    --env "PITWALL_FEATURE_USAGE=${PITWALL_FEATURE_USAGE:-on}" --env "PATH=$PATH"
