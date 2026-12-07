# ableton-render

Render Ableton Live sets in the background on macOS, and drive Serum 2 offline:
isolated worker instances, accessibility export, and VST3 macro mapping.

There is no supported way to render a Live set from a script. This repository
is the operational layer that works anyway: a second, isolated Live instance
with its own home directory and bundle identity, driven through the macOS
accessibility tree, plus the Serum 2 state and macro wiring that make external
plugins behave in an offline render.

It is the companion to two sibling projects:

- **`liveset`**: read, edit and generate `.als` files. Used here to make
  muted-track stem variants.
- **`mix-compare`**: measure a render against a reference and score the
  difference.

Each is published separately. This repository does not depend on either at
import time.

## The two hard problems

**1. Live has no CLI renderer.** There is no `-render`, no `-export`, no
`--headless`, and no render or export method in the Live Object Model, so
Remote Scripts, Max for Live and AbletonOSC cannot reach the renderer either.
The only path is the `Export Audio/Video` dialog. The release binary does
contain Ableton's internal test harness, including steps that drive that dialog,
but it is unreachable without the test build's wire server and is not a product
path. `docs/render-worker.md` has the evidence.

**2. Plugin state is opaque.** A Serum 2 patch in a set is a custom
`XferJson` container holding zstd-compressed CBOR. An empty or init state
restores cleanly and renders digital silence. A VST3 macro mapping is a
`KeyMidi` block inside a parameter, with a native value that has to be set
alongside the link, or the render is silent or far too quiet.
`docs/serum2.md` and `docs/plugin-macros.md` cover both.

## What is here

| Path | What it does |
| --- | --- |
| `bin/worker-up.sh` | create the clone bundle and sandbox, seed licence and database, launch a detached worker |
| `bin/worker-export.sh` | drive `Export Audio/Video` on a worker by pid, set mode, length and format, save and move the files |
| `bin/ax.swift`, `bin/build-ax.sh` | the accessibility helper and its build script |
| `src/ableton_render/serum.py` | parse, inspect, edit, convert and report Serum 2 state containers |
| `src/ableton_render/cli.py` | `ableton-render serum ...` subcommands |
| `docs/render-worker.md` | the worker recipe, the three blocking modals, export quirks, failure modes, cost |
| `docs/serum2.md` | container layout, sparse state, preset conversion, parameter paths, measured proofs |
| `docs/plugin-macros.md` | the verified `KeyMidi` mapping, native ranges, automation anchors, verification |

## Requirements

- macOS. The worker was measured on macOS 26.6.2 on Apple silicon (M2 Pro).
  Intel Macs and other macOS versions were not tested.
- A licensed Ableton Live 12 installation. Tested with Live 12.3.5 Suite. Other
  versions and editions are unverified; menu names and versioned paths may
  differ.
- Accessibility permission for the terminal or agent process that runs
  `bin/ax` and `osascript`. Without it, key events are dropped and every action
  fails.
- Screen Recording permission only if you want to capture a modal window for
  debugging.
- Python 3.11 or newer for the Serum state CLI.
- Serum 2 (VST3) and your own licence for the Serum parts. Nothing from Serum
  or Ableton is redistributed here.

## Quickstart: render a set

```sh
# one-time
bin/build-ax.sh

# render a copy, never the set that is open in Live
mkdir -p .worker/job
cp "some set.als" .worker/job/source.als

# launch the isolated worker (about 10 s warm)
bin/worker-up.sh .worker/job/source.als
# -> launched worker pid 12345

# export 16 bars of the master as 24-bit WAV
bin/worker-export.sh 12345 main 16 take1 .worker/job/out

# check it
afinfo .worker/job/out/take1.wav

# quit cleanly, so the next launch has no recovery dialog
osascript -e 'tell application id "com.ableton.live.worker" to quit'
```

Read `docs/render-worker.md` before building a batch on this. The Rendered Track
chooser is flaky, stems are more reliable as muted-track variants rendered in
Main mode, and a render that is silent is a failure rather than a pass.

## Quickstart: Serum state

```sh
python3 -m venv .venv
. .venv/bin/activate
pip install -e ".[test]"
pytest -q

# capture a template from a set that has one Serum 2 device
ableton-render serum from-als donor.als -o template.bin

# convert a factory preset for the same Serum build
ableton-render serum preset-to-state "Some Preset.SerumPreset" template.bin -o patch.bin

# inspect and edit
ableton-render serum state patch.bin
ableton-render serum macros patch.bin
ableton-render serum set patch.bin VoiceFilter0.plainParams.kParamFreq 0.8 -o bright.bin
```

The container format and every measured result behind these commands are in
`docs/serum2.md`. An edit that survives a round trip is not proof that it is
audible; render it.

## Multiple sessions

A second Live instance alongside your open session is verified: separate
process, separate bundle identity, separate sandbox, and your real preferences
are not touched.

Two **workers** running at once was not measured. Separate sandboxes and bundle
ids should be independent, but each costs about 2.3 GB and a Core Library scan,
and both compete for audio cores. The safe default is one worker per sandbox,
one sandbox at a time. `bin/worker-up.sh` enforces that with a pid file per
sandbox; `ABLETON_RENDER_ALLOW_CONCURRENT=1` overrides it.

Max for Live devices in the worker are also unverified. One earlier attempt
crashed just after `Max: Version ...`; the cause was not established. Test the
specific set before trusting a batch.

## Rails

- Never render the set that is open in Live. Copy it first.
- Turn `Create Analysis File` off for pipelines.
- Keep `Normalize` off when stems must sum to the mix.
- Render when the machine is idle; the worker competes for the same cores.
- Verify every render: duration, channels, sample rate, and a peak or loudness
  measurement. Silence is a failure.
- Parse the sandbox `Log.txt` for `could not be opened`, `Failed to load` and
  `missing` before accepting a job.

## Status

This is extracted from a private working pipeline and cleaned up for release.
The parts that were measured are documented as measured. The parts that were
not, notably concurrent workers and Max for Live, are labelled untested rather
than guessed. Expect the accessibility automation to need adjustment on a Live
version other than 12.3.5 or a non-English UI.

## Licence

MIT. See `LICENSE`.

## Disclaimers

Not affiliated with, endorsed by or supported by Ableton AG or Xfer Records.
Ableton, Live, Serum and related names are trademarks of their respective
owners.

No Ableton Live binary, no Serum preset, wavetable or plugin state, and no
sample or audio file is redistributed in this repository. The worker clone is
created on your machine from your own licensed installation at run time. You
need valid licences for Ableton Live and, for the Serum parts, Serum 2.

The container format and the macro mapping here were established by inspecting
files and measuring renders. They are undocumented and can change without
notice. Use on copies you can afford to lose.
