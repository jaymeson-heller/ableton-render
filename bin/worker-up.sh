#!/bin/zsh
# Launch an isolated, background Ableton Live worker on a copy of a set.
#
#   bin/worker-up.sh path/to/copy.als [sandbox-dir]
#
# The worker gets its own bundle identity, its own home directory (through
# CFFIXED_USER_HOME) and its own TMPDIR, so it never reads or writes the
# preferences, undo history or database of the Live session you are using.
#
# Render a copy, never the set that is open in Live.
#
# Environment:
#   LIVE_APP        default /Applications/Ableton Live 12 Suite.app
#   LIVE_VERSION    default 12.3.5
#   ROOT            default the repository root
#   WORKER_SANDBOX  default $ROOT/.worker/sandbox (the second argument wins)
#   WORKER_BUNDLE   default $ROOT/.worker/LiveWorker.app
#   WORKER_BUNDLE_ID default com.ableton.live.worker
#   WITH_PLUGINS=1  seed external plugin support into the sandbox: the real
#                   Preferences.cfg (VST3 search paths), plugin licences and
#                   user preset folders. Also inherits the real export folder,
#                   so check where the render actually lands.
#   ABLETON_RENDER_ALLOW_CONCURRENT=1
#                   launch even though a worker is already recorded as running
#                   for this sandbox. Two workers in one sandbox collide; two
#                   sandboxes were not measured.
#
# Requires: a licensed Live 12 install and Accessibility permission for the
# terminal or agent that will drive the worker.
set -euo pipefail

ROOT="${ROOT:-${0:A:h:h}}"
LIVE_APP="${LIVE_APP:-/Applications/Ableton Live 12 Suite.app}"
LIVE_VERSION="${LIVE_VERSION:-12.3.5}"
SET="${1:?usage: worker-up.sh <set.als> [sandbox]}"
SANDBOX="${2:-${WORKER_SANDBOX:-$ROOT/.worker/sandbox}}"
BUNDLE="${WORKER_BUNDLE:-$ROOT/.worker/LiveWorker.app}"
BUNDLE_ID="${WORKER_BUNDLE_ID:-com.ableton.live.worker}"
APP="$LIVE_APP/Contents"

if [[ ! -x "$APP/MacOS/Live" ]]; then
  print -u2 -- "error: no Live binary at $APP/MacOS/Live (set LIVE_APP)"
  exit 1
fi
if [[ ! -f "$SET" ]]; then
  print -u2 -- "error: set not found: $SET"
  exit 1
fi

mkdir -p "$SANDBOX/tmp"

# 1. One worker per sandbox. A previous worker that was not shut down cleanly
#    leaves a pid file, and a second launch in the same sandbox hits "Another
#    instance of the same Live version is running" or a splash with no window.
PIDFILE="$SANDBOX/worker.pid"
if [[ -f "$PIDFILE" ]]; then
  PREV="$(<"$PIDFILE")"
  if [[ "$PREV" == <-> ]] && kill -0 "$PREV" 2>/dev/null; then
    if [[ "${ABLETON_RENDER_ALLOW_CONCURRENT:-0}" != "1" ]]; then
      print -u2 -- "error: worker pid $PREV is still running for $SANDBOX"
      print -u2 -- "       quit it: osascript -e 'tell application id \"$BUNDLE_ID\" to quit'"
      print -u2 -- "       or set ABLETON_RENDER_ALLOW_CONCURRENT=1 to launch anyway"
      exit 1
    fi
    print -u2 -- "warning: launching a second worker for $SANDBOX (pid $PREV is alive)"
  fi
fi

# 2. Tiny clone bundle: hardlink the binary (same inode, no disk, signature
#    stays valid) and symlink the multi-gigabyte resources. The distinct path
#    and bundle id give the worker its own LaunchServices identity, so
#    AppleScript and pkill can target it without touching the user's Live.
mkdir -p "$BUNDLE/Contents/MacOS"
ln -f "$APP/MacOS/Live" "$BUNDLE/Contents/MacOS/Live"
if [[ ! -f "$BUNDLE/Contents/Info.plist" ]]; then
  cp "$APP/Info.plist" "$BUNDLE/Contents/Info.plist"
fi
ln -sfn "$APP/App-Resources" "$BUNDLE/Contents/App-Resources"
ln -sfn "$APP/Frameworks" "$BUNDLE/Contents/Frameworks"
ln -sfn "$APP/Resources" "$BUNDLE/Contents/Resources"
/usr/libexec/PlistBuddy \
  -c "Set :CFBundleIdentifier $BUNDLE_ID" \
  -c "Set :CFBundleName LiveWorker" \
  "$BUNDLE/Contents/Info.plist" >/dev/null

# 3. Sandbox home. Created once, then reused: the first run builds a Live
#    Database of roughly 2.3 GB and copies the Core Library index. Deleting
#    the sandbox costs that scan again.
DBDIR="$SANDBOX/Library/Application Support/Ableton/Live Database"
if ! ls "$DBDIR"/Live-files-*.db >/dev/null 2>&1; then
  mkdir -p "$DBDIR"
  SRC=$(ls -t "$HOME/Library/Application Support/Ableton/Live Database"/Live-files-*.db 2>/dev/null | head -1 || true)
  if [[ -n "$SRC" ]]; then
    cp -c "$SRC" "$DBDIR/$(basename "$SRC")"
    print -r -- "seeded database from $(basename "$SRC")"
  else
    print -u2 -- "warning: no Live-files-*.db to seed; expect a 'no database' modal"
  fi
fi

# 4. Authorization. Without Unlock.json Live opens a blocking welcome modal
#    and every menu item, including Export Audio/Video, stays disabled.
UDIR="$SANDBOX/Library/Application Support/Ableton/Live $LIVE_VERSION/Unlock"
REAL_UNLOCK="$HOME/Library/Application Support/Ableton/Live $LIVE_VERSION/Unlock/Unlock.json"
if [[ ! -f "$UDIR/Unlock.json" ]]; then
  if [[ -f "$REAL_UNLOCK" ]]; then
    mkdir -p "$UDIR"
    cp -c "$REAL_UNLOCK" "$UDIR/Unlock.json"
  else
    print -u2 -- "warning: no Unlock.json for Live $LIVE_VERSION; expect an authorization modal"
  fi
fi

# 5. Optional external plugin support. A fresh sandbox has no VST3 search
#    paths and hides the user preset folders, which shows up as
#    "VST3: Restore 1 failed" or "The VST3 plug-in could not be found".
if [[ "${WITH_PLUGINS:-0}" == "1" ]]; then
  PREFDIR="$SANDBOX/Library/Preferences/Ableton/Live $LIVE_VERSION"
  REAL_PREFS="$HOME/Library/Preferences/Ableton/Live $LIVE_VERSION/Preferences.cfg"
  if [[ -f "$REAL_PREFS" ]]; then
    mkdir -p "$PREFDIR"
    cp "$REAL_PREFS" "$PREFDIR/Preferences.cfg"
    print -r -- "copied Preferences.cfg (VST3 search paths and export folder)"
  else
    print -u2 -- "warning: no Preferences.cfg for Live $LIVE_VERSION"
  fi

  # Serum 2 licence and preferences. Standard plugin locations, skipped when
  # the plugin is not installed.
  SERUM_SUPPORT="$HOME/Library/Application Support/com.xfer.serum2"
  if [[ -f "$SERUM_SUPPORT/Serum2.lic" ]]; then
    mkdir -p "$SANDBOX/Library/Application Support/com.xfer.serum2"
    ln -sfn "$SERUM_SUPPORT/Serum2.lic" \
      "$SANDBOX/Library/Application Support/com.xfer.serum2/Serum2.lic"
  fi
  if [[ -f "$HOME/Library/Preferences/Serum2Prefs.json" ]]; then
    mkdir -p "$SANDBOX/Library/Preferences"
    cp "$HOME/Library/Preferences/Serum2Prefs.json" "$SANDBOX/Library/Preferences/Serum2Prefs.json"
  fi

  # User preset and wavetable folders. Add other vendors here as needed.
  mkdir -p "$SANDBOX/Music"
  for DIR in "$HOME/Music/Vital" "$HOME/Music/Diva"; do
    [[ -d "$DIR" ]] && ln -sfn "$DIR" "$SANDBOX/Music/$(basename "$DIR")"
  done
fi

# 6. Clear crash flags left by a previous SIGKILL. Otherwise the next launch
#    blocks on "Live unexpectedly quit while you were working on the Live Set".
PREFDIR="$SANDBOX/Library/Preferences/Ableton/Live $LIVE_VERSION"
mkdir -p "$PREFDIR"
rm -rf "$PREFDIR/Crash"
rm -f "$PREFDIR/CrashDetection.cfg" "$PREFDIR/CrashRecoveryInfo.cfg"

# 7. Launch detached. CFFIXED_USER_HOME is the whole trick: CoreFoundation
#    resolves ~ through it, so prefs, undo, logs and the database land in the
#    sandbox. Plain HOME is ignored by Foundation.
nohup env CFFIXED_USER_HOME="$SANDBOX" TMPDIR="$SANDBOX/tmp" \
  "$BUNDLE/Contents/MacOS/Live" "$SET" \
  > "$SANDBOX/worker.out" 2>&1 &
PID=$!
print -r -- "$PID" > "$PIDFILE"

print -r -- "launched worker pid $PID"
print -r -- "bundle:  $BUNDLE"
print -r -- "sandbox: $SANDBOX"
print -r -- "log:     $PREFDIR/Log.txt"
