# Serum 2 state, offline

Serum 2 stores its patch in an opaque container. This document describes that
container, how to convert a factory preset into a state Live can restore, how to
edit parameters offline, and which edits were proved audible with a render.

It is written against Serum 2 **2.1.4** (VST3) and Live 12.3.5 on macOS. Serum 2
is a commercial plugin from Xfer Records. Nothing here ships a preset, a
wavetable or a plugin binary; you need your own licence and installation.

## The problem

A serum patch inside a Live set is a `ProcessorState` element: a whitespace
separated hex string. Decoded, it is not XML, JSON or plain CBOR. It is a small
custom container wrapping compressed CBOR.

Two consequences matter operationally:

1. **You cannot build a patch from nothing.** A `PluginDevice` element authored
   from scratch loads, reports success and renders **digital silence**. Clone a
   donor device that Serum has already saved.
2. **An empty or init state is silent too.** `VST3: plugin processor
   successfully loaded` and `VST3: Restored: Serum 2` in the log only prove the
   plugin loaded. They say nothing about whether the patch makes sound. Capture
   a real state, or convert a factory preset, then verify with a render.

## Container layout

Both a `.SerumPreset` file and a Live `ProcessorState` use the same container.

| Offset | Size | Content |
| ---: | ---: | --- |
| 0 | 8 | `XferJson` (ASCII magic) |
| 8 | 1 | `0x00` separator |
| 9 | 4 | uint32 little-endian: header JSON length `N` |
| 13 | 4 | uint32 little-endian: `0` |
| 17 | `N` | header JSON, ASCII; no trailing NUL in processor states |
| 17+`N` | 4 | uint32 little-endian: decompressed payload length |
| 21+`N` | 4 | uint32 little-endian: payload codec, `2` = zstd, `0` = zlib |
| 25+`N` | .. | compressed frame; zstd starts `28 b5 2f fd` |

The decompressed payload is **CBOR**, not JSON. Its root is a map of module
names to module maps.

Measured examples:

| Source | File bytes | Payload bytes | Header `version` | Header `productVersion` |
| --- | ---: | ---: | ---: | --- |
| State captured from a Live set | 1,742 | 7,126 | 7.0 | 2.0.19 |
| State captured from 2.1.4 | 1,995 | 6,990 | 10.0 | 2.1.4 |
| Factory preset | 2,468 | 9,052 | 9.0 | 2.0.24 |

Two header examples:

```json
{"component":"processor","hash":"...","product":"Serum2",
 "productVersion":"2.1.4","url":"https://xferrecords.com/",
 "vendor":"Xfer Records","version":10.0}
```

```json
{"fileType":"SerumPreset","hash":"...","presetAuthor":"...",
 "presetDescription":"...","presetName":"...","product":"Serum2",
 "productVersion":"2.0.24","tags":["..."],"url":"...","vendor":"Xfer Records",
 "version":9.0}
```

The `hash` is **not** an md5 or sha of the payload, the compressed body or a
canonical CBOR encoding. Reusing the captured template's hash did not stop Live
from restoring a converted state. Treat it as opaque metadata and do not try to
recompute it.

## The CBOR tree

A 2.1.4 processor state has 162 root keys. The groups:

| Group | Keys | Notes |
| --- | --- | --- |
| Voice | `VoicePanel0`, `VoiceFilter0`, `VoiceFilter1`, `PitchQuantizer0`, `RetriggerState0`, `Global0` | filter cutoff, resonance, drive, type, master volume |
| Oscillators | `Oscillator0` to `Oscillator4` | each has `plainParams` plus sub-oscillator modules |
| Oscillator sub-types | `WTOsc0` to `WTOsc3`, `SpectralOsc*`, `SampleOsc*`, `MultiSampleOsc*`, `GranularOsc*`, `NoiseOsc3`, `SubOsc4` | wavetable path, table position, warp |
| Envelopes | `Env0` to `Env3` | attack, decay, sustain, release, curves |
| LFOs | `LFO0` to `LFO9`, `LFOPointModBus0` to `15` | rate, shape, curve and path data |
| Mod matrix | `ModSlot0` to `ModSlot63` | source, destination, amount |
| Macros | `Macro0` to `Macro7` | name plus `plainParams.kParamValue`, 0 to 100 |
| FX | `FXRack0` to `FXRack2` | a list of FX entries, each with a `type` |
| Clips and arp | `Arp0`, `ArpClip0` to `11`, `MidiClip0` to `11`, `ClipPlayer0` | host clip player data |
| Routing | `RoutingSlot0` to `RoutingSlot6` | |
| Misc | `scalars`, `tags`, `mpeEnabled`, `mpeConfig`, `mpePitchBendRange`, `version`, `product`, `productVersion`, `vendor`, `url` | |

### The sparse `plainParams` trap

`plainParams` is **not always a dict**. When every parameter in a module is at
its default, Serum writes the **string** `"default"`:

```python
tree["VoiceFilter1"]["plainParams"] == "default"
```

A converter or editor that assumes a dict will either crash or discard the edit.
Writing one key means replacing `"default"` with `{}` first. `ableton_render.serum.put`
does this automatically:

```python
from ableton_render import serum

container = serum.read_container("state.bin")
serum.put(container.tree, "VoiceFilter1.plainParams.kParamFreq", 0.25)
serum.write_container("edited.bin", container.header, container.tree)
```

### Parameter paths

Paths are dotted keys from the CBOR root. Integer segments index lists, for
example `FXRack0.FX.0.plainParams.kParamDrive`.

| Control | Path | Range or units |
| --- | --- | --- |
| Filter 1 cutoff | `VoiceFilter0.plainParams.kParamFreq` | 0 to 1, normalised |
| Filter 1 resonance | `VoiceFilter0.plainParams.kParamReso` | 0 to 100 |
| Filter 1 type | `VoiceFilter0.plainParams.kParamType` | string, e.g. `MgL24`, `FlangeP` |
| Filter 1 enable | `VoiceFilter0.plainParams.kParamEnable` | 0 or 1 |
| Wavetable position | `Oscillator0.WTOsc0.plainParams.kParamTablePos` | 0 to 100 |
| Wavetable warp | `Oscillator0.WTOsc0.plainParams.kParamWarp` | 0 to 100 |
| Oscillator octave | `Oscillator0.plainParams.kParamOctave` | semitones |
| Oscillator volume | `Oscillator0.plainParams.kParamVolume` | 0 to 100, but see below |
| Master volume | `Global0.plainParams.kParamMasterVolume` | 0 to 1 |
| Macro value | `Macro0.plainParams.kParamValue` | 0 to 100 |
| Envelope attack | `Env0.plainParams.kParamAttack` | 0 to 1 or seconds, per preset |
| FX entry | `FXRack0.FX[i]` | dict with `type`, a module key and `flex` |

`Oscillator0.plainParams.kParamVolume: 0.0` means **full**, not silence. Many
factory presets use 0.0 for the main oscillator. Do not "fix" it.

## Preset to processor state

`ableton-render serum preset-to-state PRESET TEMPLATE -o OUT`

The preset CBOR is the processor tree plus **14 preset-only keys**:

```
ClipPlayer, Filter, GranularOsc, MultiSampleOsc, Osc, SerumGUI, SpectralOsc,
WTOsc, arpBankDisplayName, clipBankDisplayName, fileType, presetAuthor,
presetDescription, presetName
```

The processor tree instead carries `component: "processor"` and a newer schema
version. The tested conversion:

1. Decode the preset and a processor state captured from the target Serum build
   (the template).
2. `deep_merge(template, preset)`, so every 2.1.4 module and key exists and the
   preset's values win.
3. Drop the 14 preset-only keys.
4. Set `component`, `product`, `productVersion` and `version` from the template.
5. Re-encode CBOR, compress with zstd, rebuild the `XferJson` header.

`--no-merge` keeps only the preset tree. It is supported but is not the tested
default, because the preset schema may be missing keys the installed Serum build
expects.

### Version rule

A state written by **2.0.19** (header `version 7.0`) fails to restore in 2.1.4
with `VST3: Restore 1 failed: Serum 2`, then renders silence. Do not reuse donor
states across minor versions. Capture a fresh template from the exact build you
will render with.

### Capturing a template

`ableton-render serum from-als SET.als -o state.bin` extracts the state from the
first Serum 2 VST3 device in a Live set. Devices are matched on the VST3 `Uid`
fields, not on a display name, so renaming the track or the device does not
break it. Put one Serum 2 device in an otherwise empty set, save it, and capture
from that.

## Editing and proving it

```sh
ableton-render serum set state.bin VoiceFilter0.plainParams.kParamFreq 0.10 -o dark.bin
ableton-render serum set state.bin VoiceFilter0.plainParams.kParamFreq 0.80 -o bright.bin
```

Both states were rendered from the same MIDI and the same set, with ffmpeg
`ebur128` and a spectral centroid measurement:

| State | Integrated | Peak | Spectral centroid | Energy above 2 kHz |
| --- | ---: | ---: | ---: | ---: |
| cutoff 0.10 | -28.5 LUFS | -11.5 dBFS | 47 Hz | 0.0% |
| cutoff 0.80 | -17.0 LUFS | -8.3 dBFS | 240 Hz | 0.6% |

A five-fold centroid shift shows the edit reached the filter rather than only
changing the level. That distinction matters: a level change alone proves
nothing about which parameter moved.

### FX chains

`ableton-render serum add-fx STATE CHAIN.SerumFX -o OUT`

Most `.SerumFX` files are the same `XferJson` container with
`fileType: "SerumFX"` and a CBOR payload. The CBOR root is one rack entry:

```json
{
  "FXDistortion": {"plainParams": {"kParamDrive": 49.6, "kParamMode": "kDownsample"}},
  "flex": [{}, {}],
  "type": 0,
  "fileType": "SerumFX",
  "product": "Serum2",
  "version": 2.002
}
```

`type` is the FX module type (0 distortion, 5 compressor, 9 hyperD, 10 bode,
13 split, and so on). To insert a chain, strip the metadata keys (`fileType`,
`product`, `productVersion`, `url`, `vendor`, `version`, `hash`) and append the
rest to `FXRack0.FX`.

Adding a `Downsample - No Bits Left` chain to a bass state:

| State | Integrated | Peak | Centroid | Energy above 2 kHz |
| --- | ---: | ---: | ---: | ---: |
| bass state, no added FX | -16.4 LUFS | -7.3 dBFS | 210 Hz | 0.2% |
| plus bitcrush chain | -14.9 LUFS | -6.0 dBFS | 2,745 Hz | 30.4% |

Four of the 163 `.SerumFX` files use codec `0` plus zlib and a custom Xfer
binary tree instead of CBOR. `add-fx` rejects those rather than guessing.
Convert one in the Serum GUI if you need it.

## Macros

Serum 2 exposes eight macros to the host as VST3 parameters:

| Macro | ParameterId |
| --- | ---: |
| 1 | 7000000 |
| 2 | 7001000 |
| 3 | 7002000 |
| 4 | 7003000 |
| 5 | 7004000 |
| 6 | 7005000 |
| 7 | 7006000 |
| 8 | 7007000 |

The formula is `7000000 + 1000 * i` for `i` from 0 to 7. This was checked across
51 local sets and against the AU build, which exposes the same ids with a 0 to 1
range. The VST3 native range is **0 to 100**, and `LastInternalRange` is 0 to 1.

Macro **names** are whatever the preset author labelled them (`CUTOFF`, `WIDTH`,
`REVERB`, `Macro 1`, ...). Names change per preset. Key on the id.

Inside the state, macros live at `Macro0.plainParams.kParamValue` to
`Macro7.plainParams.kParamValue`, 0 to 100.

### Mod matrix sources

`ModSlot.source` is `[source_id, variant]`. The eight macros are source ids
**25 to 32** for Macro 1 to 8. Source ids 6 to 13 are LFO and envelope sources
and do not respond to macro values, even though the ordering looks plausible.

Proof, with one state and `ModSlot0` pointed at `VoiceFilter0.kParamFreq` with
amount 100:

| Source | Macro 1 = 0 | Macro 1 = 100 |
| --- | --- | --- |
| `[6, 0]` | -28.5 LUFS, 130 Hz centroid | -28.5 LUFS, 130 Hz centroid (no change) |
| `[25, 0]` | -45.6 LUFS, 26 Hz centroid | -17.0 LUFS, 238 Hz centroid |

`ableton-render serum macros STATE` reports which slots are macro routes and
which macro index each uses.

Wiring a Serum macro to a Live rack macro is a separate mechanism, described in
`docs/plugin-macros.md`. The state does not contain that link.

## Measured results

Three factory presets were converted against a captured 2.1.4 state, built into
a one-track set with a 4-bar arrangement clip, rendered in the isolated worker
and measured:

| Preset | State bytes | Integrated | Peak | Centroid |
| --- | ---: | ---: | ---: | ---: |
| Bass preset from a pack | 1,931 | -16.4 LUFS | -7.3 dBFS | 210 Hz |
| Acid sequence preset | 4,010 | -17.7 LUFS | -6.5 dBFS | 1,219 Hz |
| Sub bass preset | 4,201 | -27.8 LUFS | -5.9 dBFS | 3,149 Hz |

All three were audible. The empty state and the 2.0.19 donor state were silent,
which is the point of the whole exercise.

A rack macro bound to ParameterId 7000000 and driven by a 0 to 127 track
automation moved a converted bass patch from -27.0 dB at 0 s to -16.4 dB at
2 s (peak -7.0 dBFS, overall -17.7 LUFS). The mapping mechanism and its traps
are in `docs/plugin-macros.md`.

## The worker sandbox

If you render through the isolated worker, a fresh sandbox has no VST3 search
paths, so Serum reports `The VST3 plug-in could not be found` and the render is
silent. `WITH_PLUGINS=1 bin/worker-up.sh ...` seeds:

- the real `Preferences.cfg`, copied **before every launch** because Live
  rewrites a reduced file on quit;
- `~/Library/Application Support/com.xfer.serum2/Serum2.lic`, symlinked;
- `~/Library/Preferences/Serum2Prefs.json`, copied.

The copied preferences also carry the export folder and file type, so check
where the render actually landed. See `docs/render-worker.md`.

## Limits

- The container and the state are undocumented. A Serum update can change the
  schema; the version checks in this document are against 2.1.4 only.
- The `hash` field is not reproducible and is not validated here.
- Legacy zlib `.SerumFX` chains (codec `0`, Xfer binary tree) are rejected.
- No test here covers Serum 1, a non-VST3 build, Windows or Intel Macs.
- Parameter ranges in the table are the ones observed in real states. Treat
  them as field notes, not a specification.
