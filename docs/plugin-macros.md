# External plugin macros in a Live set

Mapping a VST3 parameter to a Live rack macro, from an `.als` file rather than
the GUI, is a small piece of XML surgery with several traps that fail silently.
This document records the mechanism that Live 12.3.5 actually reads, the values
that must be set alongside it, and how to prove the mapping works.

It applies to any VST3. The concrete parameter ids used as examples come from
Serum 2 and from a second hardware-style VST3, both on Live 12.3.5.

## The link is a KeyMidi, not PluginParameterSettings

A GUI-made VST3 macro mapping in Live 12.3.5 writes **no**
`PluginParameterSettings` entry. It writes a `KeyMidi` block inside the
parameter's `ParameterValue`, exactly like a native Live device parameter.

```xml
<PluginFloatParameter Id="0">
  <ParameterId Value="4800" />
  <ParameterValue>
    <KeyMidi>
      <PersistentKeyString Value="" />
      <IsNote Value="false" />
      <Channel Value="16" />
      <NoteOrController Value="0" />
      <LowerRangeNote Value="-1" />
      <UpperRangeNote Value="-1" />
      <ControllerMapMode Value="0" />
    </KeyMidi>
    <Manual Value="100" />
    <MidiControllerRange>
      <Min Value="0" />
      <Max Value="127" />
    </MidiControllerRange>
    <AutomationTarget Id="123" />
    <ModulationTarget Id="124" />
  </ParameterValue>
</PluginFloatParameter>
```

The fields that matter:

| Field | Meaning |
| --- | --- |
| `Channel` | `16` is Live's macro bus. Not a MIDI channel in the usual sense. |
| `NoteOrController` | the **0-based** rack macro index: macro 1 is `0`, macro 8 is `7` |
| `LowerRangeNote`, `UpperRangeNote` | `-1`, unused for macros |
| `ControllerMapMode` | `0` |
| `Manual` | the parameter's current value in its **native** units |
| `MidiControllerRange` | the parameter's **native** range, not 0 to 1 |
| `AutomationTarget`, `ModulationTarget` | required ids; a parameter without them cannot be automated |

The older XML-only form, an entry under
`Preset/ParameterSettings/PluginParameterSettings` with a `MacroControlIndex`,
survives a Save As but Live 12.3.5 ignores it audibly and the Mapping Browser
stays empty. If you find that form in a generated set, the macro does nothing.

## Native range, not normalised

`MidiControllerRange` on the parameter is the plugin's own range. Two real
examples:

| Plugin | Control | ParameterId | Native range |
| --- | --- | ---: | --- |
| Serum 2 | Macro 1 to 8 | 7000000, 7001000, ... 7007000 | 0 to 100 |
| Serum 2 | Filter cutoff (state path, not a host parameter) | n/a | 0 to 1 |
| ZENOLOGY | LEVEL | 4800 | 0 to 127 |
| ZENOLOGY | CUTOFF | 4836 | -64 to 63 |
| ZENOLOGY | RESO | 4840 | -64 to 63 |
| ZENOLOGY | ATTACK | 4844 | -64 to 63 |
| ZENOLOGY | RELEASE | 4852 | -64 to 63 |
| ZENOLOGY | LFO RATE | 5600 | 0 to 1023 |

Serum 2 macros are 0 to 100 as VST3. The AU build of the same plugin exposes
0 to 1. Do not force 0 to 1 on the VST3, and do not force 0 to 100 on the AU.

### The Manual placeholder

A generated parameter slot often has `Manual` left at the framework default
`0.1234567687`. That is not a valid native value. Renders using it came out
silent or roughly 36 dB low.

Set `Manual` to a real value in native units at the same time as the mapping,
and set the rack macro's stored value to the matching point on its 0 to 127
scale:

```python
native = 50.0                          # inside the parameter's 0..100 range
minimum, maximum = 0.0, 100.0
macro_value = round((native - minimum) / (maximum - minimum) * 127)
```

The two edits are:

1. on the plugin parameter, insert the `KeyMidi` block, set `MidiControllerRange`
   to `minimum` and `maximum`, and set `Manual` to `native`;
2. on the rack macro, store `macro_value` as both the current and the default
   value.

The same work can be done with any XML library: find the parameter element,
insert the `KeyMidi` block, set `Manual`, set the two range endpoints, and make
sure the `AutomationTarget` and `ModulationTarget` ids exist and are unique.

## Automation

Track automation is the reliable route. It needs an anchor event at
`-63072000` seconds, which is Live's "before the start of the arrangement"
sentinel. Without the anchor, an envelope can be structurally present and
still not drive the parameter on export.

The shape of the two automation calls:

```python
automate_macro(track, rack, 0, [(0, 0), (16, 64), (32, 127)])
automate_plugin(track, device, 7000000, [(0, 0), (16, 50), (32, 100)])
```

Clip envelopes:

- an envelope on a macro's `ModulationTarget` was structurally valid but
  audibly inert in the tests;
- an envelope on a macro itself was structurally valid but also inert;
- **direct plugin parameter automation works** and is the fallback when only
  one parameter needs to move.

So: track automation for macro sweeps, direct parameter automation for a single
parameter, and do not rely on a clip envelope to drive a plugin.

### Live does not push stored values into the plugin

On set load, Live restores the plugin state but does not necessarily push the
stored macro values into the VST3. A macro that looks correct in the Mapping
Browser can therefore have no audible effect until it moves. Set the
parameter's `Manual` as well, or automate the macro across the rendered range.

## Plugin devices cannot be authored from scratch

A `PluginDevice` element written by hand loads and may even report success, but
did not produce audio in these tests. The VST3 state, the `Uid`, the preset and
the parameter list all need to agree.

Clone a donor:

1. Put the plugin on a track in Live, set a patch, map the parameters you care
   about, and save a donor set.
2. In the generated set, copy the whole `PluginDevice` element from the donor
   into the target track.
3. Wrap it in an Instrument Rack or Audio Effect Rack with one full-range
   chain, so the macros belong to the rack.
4. Apply the mappings to the copied device.

Cloning keeps the `Uid`, the `ProcessorState` and the parameter order, which is
what makes the `ParameterId` values meaningful.

### AU is not supported for macros

Live does not expose AU plugin parameters as rack macros. Use the VST3 build.
If only an AU is installed, the macro will never appear or never move the
parameter.

### A wrong parameter id fails silently

There is no error for an id that does not exist. Live writes the block, the set
loads, and nothing moves. Resolve ids from a donor set, from a saved GUI
mapping, or from a verified table. Never derive one from a display name.

## Worked example: Serum 2

Serum 2 exposes its eight macros as host parameters, so a Live rack macro can
drive a Serum macro, which in turn drives whatever the Serum mod matrix routes
from source ids 25 to 32. That is a two-stage link, and both stages must exist.

Verified sequence:

1. Clone a Serum 2 device from a donor set.
2. Wrap it in an Instrument Rack.
3. Map ParameterId `7000000` (Serum Macro 1) to rack macro 1 with
   `minimum=0`, `maximum=100`, `value=0`.
4. Automate rack macro 1 from 0 to 127 over two bars.
5. Render.

Result: the patch moved from -27.0 dB at 0 s to -16.4 dB at 2 s. Peak -7.0
dBFS, integrated -17.7 LUFS. The same set built with the old
`PluginParameterSettings` form stayed flat at -37.0 and -33.6 dB.

Rack macro XML is applied by Live 12.3.5. The state format behind it, including
the mod-matrix source ids, is in `docs/serum2.md`.

## Worked example: a second VST3

The same mechanism was verified on a different VST3 with different ranges:

- `LEVEL` (4800), 0 to 127: direct automation from 100 to 0 over 8 s dropped
  the render from -20.5 to -63 dB RMS.
- `CUTOFF` (4836), -64 to 63: a 0 to 127 rack macro sweep moved the spectral
  centroid from 1.36 to 2.6 kHz.
- `LEVEL` and `CUTOFF` bound to macros 1 and 2 produced a -35 to -20 dB RMS
  change across the sweep.

The point is not the specific plugin. It is that the id, the native range and
the `Manual` value must all be correct, and that only a render proves it.

## Verification protocol

Never accept XML survival as proof. In order:

1. Open the generated set in the isolated worker. It must load without a
   corrupt-set or missing-plugin modal.
2. Confirm `File > Export Audio/Video...` is enabled. If it is not, a modal is
   blocking the worker; see `docs/render-worker.md`.
3. Save As and compare the saved set against the generated one. The `KeyMidi`
   blocks, sparse parameter slots and envelopes should survive unchanged.
4. Render a section where the macro moves and measure it. A macro that changes
   level, spectrum or both is working. A flat render is a failed mapping, even
   if the XML looks perfect.

A useful shape for step 4 is a two-bar render at macro 0 and another at macro
127, then compare integrated loudness and spectral centroid. A level-only
difference is weaker evidence than a spectral change, because a wrong
parameter may still alter gain.

## Checklist

- [ ] VST3 build, not AU.
- [ ] Device cloned from a donor, not authored from scratch.
- [ ] `Channel` is 16 and `NoteOrController` is the 0-based macro index.
- [ ] `MidiControllerRange` holds the plugin's native range.
- [ ] `Manual` holds a real native value, not `0.1234567687`.
- [ ] `AutomationTarget` and `ModulationTarget` ids exist and are unique.
- [ ] Macro automation has the `-63072000` anchor.
- [ ] The worker is rendering a copy, not the set open in Live.
- [ ] A render was measured, not just the XML inspected.

## Limits

- The mechanism was verified on Live 12.3.5 only. A future build may change it.
- Parameter ids and ranges are per plugin **and per plugin version**. Re-check
  after a plugin update.
- Serum 2 macro names are user labels. Only the ids are stable.
- The ZENOLOGY ids above are from one installed version and were not checked
  against a plugin update.
- No test covers AU macro exposure on a future Live version, VST2, or Windows.
