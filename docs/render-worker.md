# Rendering a Live set in the background

Ableton Live has no command line renderer. This document explains why, then
describes the method that does work on macOS: a second, isolated Live instance
with its own home directory and bundle identity, driven through the macOS
accessibility tree.

Everything below was checked on Live 12.3.5 (Suite) on macOS. Where something
was not measured it says so.

## Why there is no CLI renderer

### No usable flags

The release binary parses `boost::program_options`, but none of the options
render, export, batch or run headless. Searching the 300 MB universal binary
for `-render`, `-export`, `-noaudio`, `-batch`, `-headless` and `-nosplash`
finds nothing that does those jobs.

The flags that do exist are:

| Flag | Behaviour |
| --- | --- |
| positional `<set.als>` | Opens that set. This is the only useful input. |
| `-h`, `--help` | Exits 1 immediately, prints nothing, creates no preferences. |
| `-quiet` | Starts normally; purpose unconfirmed. |
| `--crashpad-fd`, `--parent-process-id=` | Crash handler plumbing. |
| `--push2-*`, `--faceless`, `--emulator`, `--log-level=` | Belong to the Push 2 subprocess, not to rendering. |

Unknown flags are ignored rather than rejected. `Live -render foo.als` is a
normal GUI launch with `-render` in argv. That is easy to mistake for a working
render path if you only check that the process stayed alive.

### No LOM, Remote Script, Max for Live or OSC export

`strings` over the binary finds the render entry points only in UI classes
(`LRenderAudioDialog`, `RenderDialog.cpp`, `RenderCommands.cpp`,
`ARenderFreezeProgressDialog`, `RenderAudioPrefs`). There is no
`render`, `export_audio` or `render_pre_fader` method, so the Live Object Model
cannot reach the renderer, and every stack built on it (AbletonOSC,
`ableton-js`, MCP servers) inherits that limit.

Max for Live devices sit in the audio graph. A `buffer~` and `sfrecord~`
combination can capture audio in realtime, at 1x speed, and only what reaches
that device. That is recording, not rendering.

The Extensions SDK is not present in 12.3.5. It arrives in the 12.4.5 beta,
where a third-party extension can export arrangement clips. If it leaves beta
with a full render API, most of this document becomes obsolete. Re-check it.

### The test harness in the release binary

The binary also contains Ableton's own cucumber-cpp acceptance harness, "Flice",
including the steps that drive the render dialog:

```
^I let Flice (not )?keep render results$
^I wait for the render dialog to reach more than ([0-9.]+)%$
^I let Splice render the selection to the file '(.*)' in the temporary folder '(.*)'$
pTestableFlice->simulateSearchWithSound(ExportPath.u8string().c_str())
pTestableFlice->canRenderSelection()
```

There is a `Cucumber Wire Server` and an `Install acceptance test runner` hook.
So Ableton does render through internal commands, and a scripted path exists
inside the app. It is reachable only by starting the test wire server with the
right feature files, it is undocumented, and it would break on any update.
Treat it as a curiosity, not a product path.

## The isolated worker

The trick is not "run Live twice". It is "run Live with a different home
directory and a different bundle identity". CoreFoundation resolves `~`
through `CFFIXED_USER_HOME`; plain `HOME` is ignored by `NSHomeDirectory()`.
Live then keeps preferences, Undo, logs, reports, the Live Database and even the
Splice plugin inside the sandbox.

The real `~/Library/Preferences/Ableton/Live 12.3.5/Preferences.cfg` mtime does
not change while the worker runs and renders. That was measured.

### Recipe

`bin/worker-up.sh` performs all of this. In order:

1. **Guard.** Refuse to launch when `$SANDBOX/worker.pid` names a live process,
   unless `ABLETON_RENDER_ALLOW_CONCURRENT=1` is set.
2. **Clone bundle.** Create a small `.app` whose executable is a **hardlink** to
   `Live.app/Contents/MacOS/Live`, and symlink `App-Resources`, `Frameworks`
   and `Resources` back to the real install. The hardlink shares the inode, so
   the code signature stays valid and no disk is used; the symlinks share the
   7.6 GB of resources.
3. **Change the identity.** Set `CFBundleIdentifier` to
   `com.ableton.live.worker` (configurable) and `CFBundleName` to `LiveWorker`.
   `lsappinfo` then shows a separate ASN, AppleScript can target the worker by
   bundle id, and `pkill -f "/Applications/Ableton Live 12 Suite.app"` cannot
   hit it.
4. **Seed the sandbox.** Copy the newest
   `~/Library/Application Support/Ableton/Live Database/Live-files-*.db` with
   `cp -c` (copy-on-write clones, no extra disk) and `Unlock.json` for the same
   Live version.
5. **Clear crash flags.** Remove `Crash*`, `CrashDetection.cfg` and
   `CrashRecoveryInfo.cfg` from the sandbox preference folder.
6. **Launch detached** with `nohup env CFFIXED_USER_HOME=<sandbox>
   TMPDIR=<sandbox>/tmp <bundle>/Contents/MacOS/Live <set.als>`.

The script prints `launched worker pid N` and records N in
`$SANDBOX/worker.pid`.

### What it costs

| Metric | Measured |
| --- | --- |
| Warm start to `Finish building application` | about 10 s |
| Cold start, including plugin scan of a large set | 25 to 50 s |
| One-off `Setting up Core Library...` | about 6 s |
| Sandbox on disk after the first full run | about 2.3 GB |
| Sandbox before the Core Library scan | about 100 MB |
| Main render, 4 bars (8 s) at 24-bit/44.1 kHz | 1.7 s wall clock, about 4.7x realtime |
| Real preferences touched | none (mtimes checked) |

Create the sandbox once and reuse it. Deleting it re-triggers the Core Library
scan and the 2.3 GB.

## The three blocking modals

Each of these makes **every menu item report `enabled = false`**, including
`File > Export Audio/Video...`. There is no visible dialog in front of you if it
is behind another window, so it looks like a hang.

| Modal | Trigger | Text |
| --- | --- | --- |
| Authorization | sandbox home has no `Unlock.json` | "Welcome to Ableton Live 12 / Please take a moment to authorize your software" |
| No database | fresh home, no `Live-files-*.db` | "Can't access file database: No Database file found" |
| Crash recovery | previous instance was killed, not quit | "Live unexpectedly quit while you were working on the Live Set ... Would you like to recover your work?" |

The windows are custom-drawn, so their text is not in the accessibility tree.
To read one, capture the window by CGWindow id (`screencapture -l <id>`, which
needs Screen Recording permission), or find the buttons by role and their
`description` values ("No", "Yes", "Authorize later").

`bin/worker-up.sh` prevents all three: it seeds the database and `Unlock.json`
and clears the crash flags before every launch. The remaining way to trigger
recovery is to kill a worker instead of quitting it.

## Accessibility export

Live 12 exposes its custom UI through AX properly, which is what makes this
practical.

### The dialog

`File > Export Audio/Video...` opens a 292x621 dialog with 51 elements. The
ones that matter:

| Element | Kind | Notes |
| --- | --- | --- |
| `Rendered Track Chooser` | popup | `Main`, `All Individual Tracks`, `Selected Tracks Only`, then each track by name |
| `Start of Rendered Sample (Bar/Beat/Sixteenths)` | sliders | |
| `Length of Rendered Sample (Bar/Beat/Sixteenths)` | sliders | |
| `Include Return and Main Effects` | switch | disabled when Main is chosen |
| `Render as Loop`, `Convert to Mono`, `Normalize` | switches | |
| `Create Analysis File` | switch | default On; turn it off for pipelines |
| `Sample Rate` | popup | |
| `Encode PCM`, `Encode MP3`, `Create Video` | switches | |
| `File Type` | popup | order is WAV, AIFF, FLAC |
| `Recording Bit Depth` | popup | |
| `Dither Options` | popup | |
| `Export`, `Cancel` | buttons | |

### Controls ignore value writes

`AXUIElementSetAttributeValue` on a popup or slider returns `success`, and Live
ignores it. Reading works; writing does not.

The working method is:

1. set `AXFocused` on the element;
2. post key events to the **pid** with `CGEventPostToPid`.

No app activation, no Space switch, no focus theft. Keyboard and text events
work on a hidden window. `bin/ax.swift` provides `focusd`, `pressd`, `key`,
`type` and `act` for this.

Popups accept Up and Down once opened. The `Rendered Track Chooser` usually
needs one `AXPress` before the arrows take effect; in one session it needed a
single foreground click. Numeric sliders turn into editable fields when
focused, so typing `16` into the bar field works and is more reliable than 16
`AXIncrement` actions.

Menu items can be clicked on an inactive app through System Events:

```sh
osascript -e 'tell application "System Events" to tell (first process whose unix id is 1234) \
  to click menu item "Export Audio/Video..." of menu 1 of menu bar item "File" of menu bar 1'
```

### Main and stems

Mode `main` writes one file. Mode `all` writes the master plus one file per
track plus one per return track. For a set with 11 tracks and 2 returns that was
14 files:

```
stems.wav                      (main mix)
stems Plane of Origin.wav
stems Cluster Plane.wav
stems A-Reverb.wav             (return track)
stems B-Delay.wav              (return track)
```

Two rails:

- `Normalize` must stay off, or the stems no longer sum to the mix.
- `Include Return and Main Effects` is disabled in Main mode and on for stems.
  Returns arrive as their own files, so do not also fold them into track stems.

`.asd` analysis sidecars are written unless `Create Analysis File` is off.

### The chooser is flaky

Selecting anything other than `Main` depends on the `Rendered Track Chooser`
opening and accepting arrow keys. It worked with `AXPress` in one session and
needed a foreground click in another. This is the least reliable part of the
pipeline.

The reliable workaround for per-part files is to avoid the chooser entirely:
build one copy of the set per part with every other track muted, then render
each copy in `Main` mode. That is deterministic, works on a hidden window, and
gives clean per-part files with all return and master processing included.

With a library that can mute tracks in an `.als` (for example the `liveset`
companion project), the variant step is one loop: load a copy, mute every track
except the part you want, save it under a new name, and repeat for each part.

`bin/worker-export.sh <pid> all ...` exists for the case where the chooser does
work. Do not build a batch on it without a fallback.

### The Save panel

Live uses its own save sheet (`AXSplitGroup` with `Where:`, `Save Audio File
As:`, `Tags:`), not `NSSavePanel`. Consequences:

- `Cmd+Shift+G` does nothing; there is no path entry.
- **Typing an absolute path into the name field does not work.** It saves a
  literal colon-escaped filename in the current folder, for example
  `:Users:someone:renders:out.wav`.

Use only the leaf name. The default folder is the sandbox's `~/Desktop`, which
is exactly what you want for isolation. `bin/worker-export.sh` sets the name
with `ax set`, presses Save, waits for the file count to settle, then moves the
files to the output directory.

## Multiple sessions

A second Live instance alongside the user's session **is verified**. Both appear
in `lsappinfo` with different bundle ids and paths, and the worker renders while
the user's set stays open.

Whether two *workers* can run at once was **not measured**. Separate sandboxes
and separate bundle ids should be independent, but each costs about 2.3 GB and a
Core Library scan, and both compete for the same audio cores. Until someone
measures it, the safe default is:

- one worker per sandbox;
- one sandbox at a time.

`bin/worker-up.sh` enforces the first half with a pid file per sandbox. It
refuses to launch when that pid is still alive. Set
`ABLETON_RENDER_ALLOW_CONCURRENT=1` to override, for example when you know the
old process is a zombie or you are deliberately testing two workers.

If you do test concurrency, give each worker its own `WORKER_SANDBOX`,
`WORKER_BUNDLE` and `WORKER_BUNDLE_ID`, and check `Log.txt` in both sandboxes
for `Another instance of the same Live version is running`.

Two options with stronger isolation were not pursued: a separate macOS login
user and a VM. Both work in principle and cost admin rights, disk and setup
time.

## Failure modes

| Symptom | Cause | Fix |
| --- | --- | --- |
| `Another instance of the same Live version is running` | a previous worker left a lock or a modal | quit it gracefully, kill the pid, remove the sandbox `Crash*` files, relaunch |
| Splash never leaves, no window | a modal is up, or two workers share a sandbox | inspect windows by pid, capture the window, run one worker per sandbox |
| Every menu item disabled | authorization, database or crash-recovery modal | seed `Unlock.json` and the database, clear crash flags |
| Export disabled | a modal is blocking the menu bar | see above; check the sandbox `Log.txt` for `Message Box` |
| Chooser will not change | the chooser never opened | use the muted-track variant, or render `Main` |
| Save produces an odd filename | an absolute path was typed | leaf name only, then move the file |
| Silent or quiet render | missing sample or plugin, or a placeholder parameter value | parse `Log.txt` for `could not be opened`, `Failed to load`, `missing` |
| `osascript ... quit` times out | a modal or save sheet is open | kill the pid, then clear crash flags before the next launch |
| System Events times out reading a menu | machine under load | retry with a longer timeout; it is not a render failure |
| Worker dies right after `Max: Version ...` | Max for Live contention, seen once | avoid M4L sets in the worker, or use a separate macOS user; untested beyond that observation |

Always quit gracefully:

```sh
osascript -e 'tell application id "com.ableton.live.worker" to quit'
```

A graceful quit removes `CrashDetection.cfg`, so the next launch has no
recovery dialog. `SIGTERM` and `SIGKILL` do not.

## External plugins in the sandbox

The sandbox hides the real home, so plugins that keep user data under `~/Music`
or `~/Library` lose it. Symptoms are `VST3: Restore 1 failed: <plugin>` or
`The VST3 plug-in could not be found`, followed by a silent render.

`WITH_PLUGINS=1 bin/worker-up.sh ...` seeds the common cases:

- copies the real `Preferences.cfg`, which is where the VST3 system-folder
  search path lives. `PluginScanDb.txt` alone is not enough;
- symlinks `~/Music/Vital` and `~/Music/Diva` into the sandbox when present;
- symlinks the Serum 2 licence and copies `Serum2Prefs.json` when present.

Two cautions:

1. Live rewrites a reduced `Preferences.cfg` on quit and loses the VST3 folder
   setting, so the copy has to be refreshed before each launch. That is why the
   script does it every time rather than only when the file is missing.
2. The copied preferences also carry the **export folder and file type**. A
   pipeline that expects files in `$SANDBOX/Desktop` can end up with MP3 320 in
   a real music folder. `bin/worker-export.sh` forces WAV, and reads the actual
   `File Type` value, but it still saves into whatever folder the sheet opens.
   Check where the file landed before measuring it. A file named `*.wav` may be
   MP3 inside.

## Resource cost and scheduling

- About **2.3 GB per sandbox**, once.
- About 11 MB per stereo minute at 24-bit/44.1 kHz, or about 130 MB per minute
  at 32-bit/96 kHz.
- Rendering competes for the same cores as the user's realtime audio. Run
  batches when the machine is idle, not while they are playing or recording.

## Quickstart

```sh
# one-time
bin/build-ax.sh

# render a copy, never the set that is open in Live
mkdir -p .worker/job
cp "some set.als" .worker/job/source.als

# launch the isolated worker
bin/worker-up.sh .worker/job/source.als
# -> launched worker pid 12345

# wait for readiness, then export 16 bars of the master as 24-bit WAV
bin/worker-export.sh 12345 main 16 take1 .worker/job/out

# inspect the result
afinfo .worker/job/out/take1.wav

# quit cleanly
osascript -e 'tell application id "com.ableton.live.worker" to quit'
```

`bin/worker-export.sh` returns exit code 4 and prints `LIVE_EXPORT_UI_FAILED`
when the dialog cannot be driven. It writes an AX dump next to its log so the
failure can be diagnosed without repeating the run.

## Verified and unverified

Verified on Live 12.3.5, macOS, one machine:

- isolated worker launch, render and clean quit;
- Main export at 24-bit WAV, faster than realtime;
- `All Individual Tracks` producing track and return stems;
- a second Live instance coexisting with an open user session;
- the three modals and their fixes;
- real preferences untouched while the worker ran.

Not measured, and therefore not claimed:

- two workers running concurrently;
- Max for Live devices in the worker (one crash observed, cause unconfirmed);
- `Selected Tracks Only` honouring a selection made through LOM or OSC;
- non-English Live UI or a Live version other than 12.3.5;
- reliability of the `Rendered Track Chooser` over many runs.
