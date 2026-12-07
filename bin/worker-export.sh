#!/bin/zsh
# Drive Live's Export Audio/Video dialog on a background worker.
#
#   bin/worker-export.sh <pid> <main|all|selected|track:<name>> <bars> <name> [outdir] [startbar]
#
# Modes: main renders the master, all renders one file per track plus returns,
# selected uses Live's current selection, track:<name> renders one track. The
# Rendered Track chooser is flaky in the background; for reliable per-part
# stems render one muted-track variant per part in Main mode instead.
#
# Hardening kept from the prototype:
#   - one dialog lookup through the AX tree, no window-manager dependency
#   - reuses an already open Export dialog
#   - every failure prints LIVE_EXPORT_UI_FAILED and writes an AX dump
#   - writes the export log beside the render when OUTDIR is supplied
#   - optional startbar sets the render start bar
#
# Environment:
#   AX       default $ROOT/bin/ax
#   SANDBOX  default $ROOT/.worker/sandbox
#   OUTDIR   positional argument 5, or unset to leave files in the sandbox
#
# Tested against Live 12.3.5 (English menus) on macOS.
set -euo pipefail

ROOT="${ROOT:-${0:A:h:h}}"
AX="${AX:-$ROOT/bin/ax}"
SANDBOX="${SANDBOX:-${WORKER_SANDBOX:-$ROOT/.worker/sandbox}}"
PID="${1:?pid}"; MODE="${2:?mode}"; BARS="${3:?bars}"; NAME="${4:?name}"
OUTDIR="${5:-}"
STARTBAR="${6:-}"
LOG="${LIVE_EXPORT_LOG:-${TMPDIR:-/tmp/}live-worker-export.$$.log}"

if [[ ! -x "$AX" ]]; then
  print -u2 -- "error: $AX is missing or not executable; run bin/build-ax.sh"
  exit 2
fi

say() { print -r -- "$@" | tee -a "$LOG" }

fail() {
  say "LIVE_EXPORT_UI_FAILED: $1"
  {
    print -r -- "pid: $PID"
    TITLES=$(osascript -e "tell application \"System Events\" to tell (first process whose unix id is $PID) to get name of every window" 2>&1 || true)
    print -r -- "windows: $TITLES"
    print -r -- "--- ax tree: Export Audio/Video ---"
    "$AX" "$PID" tree "Export Audio/Video" 4 2>&1 || true
    print -r -- "$TITLES" | sed 's/, /\n/g' | while IFS= read -r title; do
      [[ -n "$title" ]] || continue
      print -r -- "--- ax tree: $title ---"
      "$AX" "$PID" tree "$title" 4 2>&1 || true
    done
    print -r -- "--- system events window 1 ---"
    osascript -e "tell application \"System Events\" to tell (first process whose unix id is $PID) to get entire contents of window 1" 2>&1 | head -200 || true
  } > "${LOG}.ax"
  say "ax dump: ${LOG}.ax"
  exit 4
}

dialog_tree() { "$AX" "$PID" tree "Export Audio/Video" 2 2>/dev/null || true; }
dialog_present() {
  local tree
  tree="$(dialog_tree)"
  # The main window tree also contains the File > Export menu item. Only the
  # dialog has the rendered-track chooser, so that is the signature.
  [[ "$tree" == *"Rendered Track Chooser"* ]]
}
value_of() {
  local out
  out="$(dialog_tree | awk -v needle="$1" '
    index($0, needle) {
      if (match($0, /value=/)) {
        v = substr($0, RSTART + 6)
        sub(/ FOCUSED$/, "", v)
        if (v != "" && v != needle) { print v; exit }
      }
    }' || true)"
  print -r -- "$out"
  return 0
}
slider_path() {
  dialog_tree | awk -v needle="$1" 'index($0, needle) && /AXSlider/ {print $1; exit}'
}
set_slider() {
  local desc="$1" value="$2" element_path current steps i
  element_path=$(slider_path "$desc")
  [[ -n "$element_path" ]] || return 1
  current=$(value_of "$desc")
  [[ -n "$current" ]] || return 1
  if [[ "$current" != "$value" ]]; then
    if (( current > value )); then
      steps=$((current - value))
      for ((i = 0; i < steps; i++)); do
        "$AX" "$PID" act "Export Audio/Video" "$element_path" AXDecrement >/dev/null 2>&1 || break
      done
    else
      steps=$((value - current))
      for ((i = 0; i < steps; i++)); do
        "$AX" "$PID" act "Export Audio/Video" "$element_path" AXIncrement >/dev/null 2>&1 || break
      done
    fi
    sleep 0.2
  fi
  [[ "$(value_of "$desc")" = "$value" ]] && return 0
  # Fallback: focusing a Live slider turns it into an editable text field.
  "$AX" "$PID" focusd "Export Audio/Video" AXSlider "$desc" >/dev/null 2>&1 || return 1
  "$AX" "$PID" type "$value" >/dev/null 2>&1 || return 1
  sleep 0.2
  [[ "$(value_of "$desc")" = "$value" ]]
}

# --- Open or reuse the export dialog --------------------------------------
if dialog_present; then
  say "export dialog already open; reusing it"
else
  if ! kill -0 "$PID" 2>/dev/null; then
    fail "worker pid $PID is not running"
  fi
  if [[ ! -d "$SANDBOX/Desktop" ]]; then
    mkdir -p "$SANDBOX/Desktop" 2>/dev/null || true
  fi
  MENU_STATE=""
  for i in {1..60}; do
    MENU_STATE=$(osascript -e "tell application \"System Events\" to tell (first process whose unix id is $PID) to get enabled of menu item \"Export Audio/Video...\" of menu 1 of menu bar item \"File\" of menu bar 1" 2>&1 || true)
    print -r -- "$MENU_STATE" | grep -qx "true" && break
    kill -0 "$PID" 2>/dev/null || fail "worker exited while waiting for its menu bar"
    if print -r -- "$MENU_STATE" | grep -qi "false"; then
      WINDOWS=$(osascript -e "tell application \"System Events\" to tell (first process whose unix id is $PID) to get name of every window" 2>&1 || true)
      if print -r -- "$WINDOWS" | grep -Eiq "welcome|authori[sz]e|recover|unexpectedly|dialog|modal"; then
        fail "a modal dialog is blocking the worker: $WINDOWS"
      fi
    fi
    sleep 2
  done
  if ! print -r -- "$MENU_STATE" | grep -qx "true"; then
    fail "export menu did not become ready after 120s: $MENU_STATE"
  fi
  osascript -e "tell application \"System Events\" to tell (first process whose unix id is $PID) to click menu item \"Export Audio/Video...\" of menu 1 of menu bar item \"File\" of menu bar 1" >/dev/null 2>&1 \
    || fail "could not click File > Export Audio/Video"
  for i in {1..24}; do
    dialog_present && break
    sleep 0.5
  done
  dialog_present || fail "Export Audio/Video dialog did not appear"
fi
sleep 1

# --- Rendered track -------------------------------------------------------
case "$MODE" in
  main) WANT="Main" ;;
  all) WANT="All Individual Tracks" ;;
  selected) WANT="Selected Tracks Only" ;;
  track:*) WANT="${MODE#track:}" ;;
  *) fail "bad mode: $MODE" ;;
esac

CUR=$(value_of 'Rendered Track Chooser')
[[ -n "$CUR" ]] || fail "Rendered Track Chooser not found in the AX tree"

# The chooser ignores AXValue writes and is flaky. Main is the default and
# needs no interaction; for other modes prefer a muted-track variant.
if [ "$CUR" != "$WANT" ]; then
  "$AX" "$PID" focusd "Export Audio/Video" AXPopUpButton "Rendered Track Chooser" >/dev/null 2>&1 || true
  "$AX" "$PID" pressd "Export Audio/Video" AXPopUpButton "Rendered Track Chooser" >/dev/null 2>&1 || true
  for i in {1..40}; do
    CUR=$(value_of 'Rendered Track Chooser')
    [ "$CUR" = "$WANT" ] && break
    "$AX" "$PID" key down >/dev/null 2>&1 || true
    sleep 0.15
  done
fi
if [ "$(value_of 'Rendered Track Chooser')" != "$WANT" ]; then
  fail "could not select $WANT (still $(value_of 'Rendered Track Chooser'))"
fi
say "rendered track: $(value_of 'Rendered Track Chooser')"

# --- Length ---------------------------------------------------------------
for control in "Length of Rendered Sample (Bar)" "Length of Rendered Sample (Beat)" "Length of Rendered Sample (Sixteenths)"; do
  [[ -n "$(value_of "$control")" ]] || fail "$control not found in the AX tree"
done
# Set Bar first: at 0 bars + 1 sixteenth, AXDecrement on Sixteenths cannot
# move, so zeroing the sub-bar fields before the bar is set fails.
if [[ "$(value_of "Length of Rendered Sample (Bar)")" != "$BARS" ]]; then
  set_slider "Length of Rendered Sample (Bar)" "$BARS" \
    || fail "could not set the bar length to $BARS (still $(value_of "Length of Rendered Sample (Bar)"))"
fi
for control in "Length of Rendered Sample (Beat)" "Length of Rendered Sample (Sixteenths)"; do
  current=$(value_of "$control")
  if [[ "$current" != "0" && "$current" != "0.0" ]]; then
    set_slider "$control" 0 || fail "could not reset $control (still $(value_of "$control"))"
  fi
done
say "length: $(value_of 'Length of Rendered Sample (Bar)') bars"

# --- Start ----------------------------------------------------------------
if [[ -n "$STARTBAR" ]]; then
  for control in "Start of Rendered Sample (Bar)" "Start of Rendered Sample (Beat)" \
                 "Start of Rendered Sample (Sixteenths)"; do
    [[ -n "$(value_of "$control")" ]] || fail "$control not found in the AX tree"
  done
  set_slider "Start of Rendered Sample (Bar)" "$STARTBAR" \
    || fail "could not set the start bar to $STARTBAR (still $(value_of "Start of Rendered Sample (Bar)"))"
  for control in "Start of Rendered Sample (Beat)" "Start of Rendered Sample (Sixteenths)"; do
    current=$(value_of "$control")
    if [[ "$current" != "1" && "$current" != "1.0" ]]; then
      set_slider "$control" 1 || fail "could not reset $control (still $(value_of "$control"))"
    fi
  done
  say "start: bar $(value_of 'Start of Rendered Sample (Bar)')"
fi

# --- Format (sticky in prefs, set once) ----------------------------------
FILE_TYPE=$(value_of 'File Type')
FILE_TYPE_PATH=$(dialog_tree | awk '/AXPopUpButton/ && /File Type/ {print $1; exit}')
if [[ -n "$FILE_TYPE_PATH" && "$FILE_TYPE" != "WAV" ]]; then
  "$AX" "$PID" focusd "Export Audio/Video" AXPopUpButton "File Type" >/dev/null 2>&1 || true
  # order is WAV, AIFF, FLAC; Up from AIFF wraps to WAV
  for i in {1..4}; do
    [[ "$(value_of 'File Type')" = "WAV" ]] && break
    "$AX" "$PID" key up >/dev/null 2>&1 || true
    sleep 0.1
  done
  FILE_TYPE=$(value_of 'File Type')
  [[ "$FILE_TYPE" = "WAV" ]] || fail "could not select WAV (still $FILE_TYPE)"
fi
BIT_DEPTH=$(value_of 'Recording Bit Depth')
[[ -n "$BIT_DEPTH" ]] || fail "Recording Bit Depth chooser not found in the AX tree"
if [[ "$BIT_DEPTH" != "24" ]]; then
  "$AX" "$PID" focusd "Export Audio/Video" AXPopUpButton "Recording Bit Depth" >/dev/null 2>&1 || true
  "$AX" "$PID" key down >/dev/null 2>&1 || true
  BIT_DEPTH=$(value_of 'Recording Bit Depth')
  # Some Live builds keep the popup at 16 even when it is focused; a 16-bit
  # check render is still useful, so warn instead of aborting.
  [[ "$BIT_DEPTH" = "24" ]] || say "warning: staying at ${BIT_DEPTH}-bit"
fi
say "format: ${FILE_TYPE:-WAV} $BIT_DEPTH bit"

"$AX" "$PID" pressd "Export Audio/Video" AXButton "Export" >/dev/null 2>&1 || fail "Export button not found"
SAVE_READY=false
for i in {1..24}; do
  if "$AX" "$PID" tree "Save" 1 2>/dev/null | grep -q "AX"; then
    SAVE_READY=true
    break
  fi
  sleep 0.25
done
$SAVE_READY || fail "Save panel did not appear"
sleep 1

# --- Save panel -----------------------------------------------------------
# Live's panel is custom: typing an absolute path into "Save Audio File As"
# creates a literal colon-escaped filename in the current folder. Only the
# leaf name is usable; then move the result. The field and button paths are
# found from the AX tree because they move between Live builds.
SAVE_TREE=$("$AX" "$PID" tree "Save" 4 2>/dev/null || true)
SAVE_FIELD=$(print -r -- "$SAVE_TREE" | awk '/AXTextField/ && /value=.*\.wav/ {print $1; exit}')
SAVE_BUTTON=$(print -r -- "$SAVE_TREE" | awk '/AXButton/ && /title=Save/ {print $1; exit}')
[[ -n "$SAVE_FIELD" ]] || fail "save name field not found in the Save panel"
[[ -n "$SAVE_BUTTON" ]] || fail "Save button not found in the Save panel"
"$AX" "$PID" set "Save" "$SAVE_FIELD" "$NAME.wav" >/dev/null 2>&1 || fail "could not set the save name"
"$AX" "$PID" press "Save" "$SAVE_BUTTON" >/dev/null 2>&1 || fail "could not press Save"
say "saving as $NAME.wav"

# --- Wait -----------------------------------------------------------------
N2=0
for i in {1..600}; do
  sleep 1
  N=$(ls -1 "$SANDBOX/Desktop/$NAME"*.wav 2>/dev/null | wc -l | tr -d ' ' || true)
  [ "${N:-0}" -gt 0 ] || continue
  sleep 2
  N2=$(ls -1 "$SANDBOX/Desktop/$NAME"*.wav 2>/dev/null | wc -l | tr -d ' ' || true)
  [ "$N" = "${N2:-0}" ] && break
done
[ "${N2:-0}" -gt 0 ] || fail "export produced no WAV files"
say "wrote $N2 file(s)"

if [ -n "$OUTDIR" ]; then
  mkdir -p "$OUTDIR"
  mv "$SANDBOX/Desktop/$NAME"*.wav "$OUTDIR"/ || fail "could not move the WAV files to $OUTDIR"
  mv "$SANDBOX/Desktop/$NAME"*.asd "$OUTDIR"/ 2>/dev/null || true
  cp "$LOG" "$OUTDIR/worker-export.log" 2>/dev/null || true
  say "moved to $OUTDIR"
fi

say "export complete"
