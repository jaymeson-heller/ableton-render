"""Serum 2 preset and processor-state containers.

Both a factory ``.SerumPreset`` file and the ``ProcessorState`` blob that Live
stores inside a Serum 2 VST3 device use one container format::

    "XferJson" 0x00 | u32le header_json_len | u32le 0 | header JSON
    u32le payload_len | u32le codec | payload

The payload is zstd-compressed CBOR (codec ``2``). Some legacy files use zlib
with codec ``0``; both are readable here.

The CBOR root is a map of module names to module maps. A module's
``plainParams`` is normally a dict, but it is the **string** ``"default"``
when every parameter in that module is at its default. That sparse form is
why :func:`put` has to create the dict before writing a single key.

The module deliberately stops at state manipulation. It does not load plugins,
and it cannot tell you whether a state makes sound: an empty or init state
restores cleanly and renders digital silence. Verify with a render.
"""

from __future__ import annotations

import copy
import gzip
import json
import re
import struct
import xml.etree.ElementTree as ET
import zlib
from dataclasses import dataclass
from pathlib import Path

import cbor2
import zstandard

MAGIC = b"XferJson"
CODEC_ZSTD = 2
CODEC_ZLIB = 0

#: Keys that exist in a preset file but not in a processor state. A converted
#: state keeps only the processor tree.
PRESET_ONLY = frozenset(
    {
        "ClipPlayer",
        "Filter",
        "GranularOsc",
        "MultiSampleOsc",
        "Osc",
        "SerumGUI",
        "SpectralOsc",
        "WTOsc",
        "arpBankDisplayName",
        "clipBankDisplayName",
        "fileType",
        "presetAuthor",
        "presetDescription",
        "presetName",
    }
)

#: Metadata a ``.SerumFX`` chain carries outside its rack entry.
FX_META = frozenset(
    {"fileType", "product", "productVersion", "url", "vendor", "version", "hash"}
)

#: Mod-matrix source ids 25..32 are Macro 1..8. Ids 6..13 are LFO and
#: envelope sources and do not respond to macro values.
MACRO_SOURCE_BASE = 25
MACRO_COUNT = 8

#: Live's VST3 ParameterIds for the eight Serum 2 macros. Native range 0..100.
SERUM_MACRO_IDS = tuple(7_000_000 + 1_000 * i for i in range(MACRO_COUNT))
MACRO_RANGE = (0.0, 100.0)

#: Uid fields of the Serum 2 VST3 device inside a Live set.
SERUM2_UID_FIELDS = ["1448297816", "1718833267", "1701999981", "540147712"]

#: The sparse-state marker described above.
SPARSE_DEFAULT = "default"

__all__ = [
    "CODEC_ZLIB",
    "CODEC_ZSTD",
    "Container",
    "FX_META",
    "MACRO_COUNT",
    "MACRO_RANGE",
    "MACRO_SOURCE_BASE",
    "MAGIC",
    "PRESET_ONLY",
    "SERUM2_UID_FIELDS",
    "SERUM_MACRO_IDS",
    "SPARSE_DEFAULT",
    "add_fx",
    "build_container",
    "deep_merge",
    "describe",
    "fx_entry",
    "parse_container",
    "preset_to_state",
    "put",
    "read_container",
    "state_from_als",
    "walk",
    "write_container",
]


@dataclass(frozen=True)
class Container:
    """A decoded ``XferJson`` blob."""

    header: dict
    tree: object
    codec: int = CODEC_ZSTD
    payload_bytes: int = 0

    @property
    def is_zstd(self) -> bool:
        return self.codec == CODEC_ZSTD


# ---------------------------------------------------------------------------
# container
# ---------------------------------------------------------------------------


def _decompress(payload: bytes, declared_len: int) -> bytes:
    if payload[:4] == b"\x28\xb5\x2f\xfd":
        limit = declared_len if declared_len > 0 else 1 << 31
        return zstandard.ZstdDecompressor().decompress(payload, max_output_size=limit)
    if payload[:1] == b"\x78":  # zlib default, best or fastest header
        return zlib.decompress(payload)
    raise ValueError(f"unknown payload codec (first bytes {payload[:4].hex()})")


def parse_container(blob: bytes) -> Container:
    """Decode a complete ``XferJson`` blob.

    Raises ``ValueError`` for a bad magic, a missing separator, a truncated
    header or an unknown payload codec.
    """
    if len(blob) < 25:
        raise ValueError(f"blob is too short for an XferJson container ({len(blob)} bytes)")
    if blob[:8] != MAGIC:
        raise ValueError(f"not an XferJson container (magic {blob[:8]!r})")
    if blob[8] != 0:
        raise ValueError("byte 8 must be the NUL separator")
    header_len = struct.unpack_from("<I", blob, 9)[0]
    header_start = 17
    header_end = header_start + header_len
    if header_end + 8 > len(blob):
        raise ValueError("header length runs past the end of the blob")
    raw_header = blob[header_start:header_end].rstrip(b"\x00")
    header = json.loads(raw_header or b"{}")
    if not isinstance(header, dict):
        raise ValueError("header JSON is not an object")
    payload_len, codec = struct.unpack_from("<II", blob, header_end)
    payload = blob[header_end + 8 :]
    tree = cbor2.loads(_decompress(payload, payload_len))
    return Container(header=header, tree=tree, codec=codec, payload_bytes=payload_len)


def build_container(header: dict, tree: object, level: int = 9) -> bytes:
    """Encode a header and CBOR tree into an ``XferJson`` blob.

    The header JSON is compact and the footer records the uncompressed payload
    length, so a rebuilt blob parses back to an equal tree. The bytes are not
    guaranteed to match the original file: compression level and JSON key
    order may differ, and the header ``hash`` is opaque metadata that this
    module never recomputes.
    """
    header_json = json.dumps(header, separators=(",", ":")).encode("utf-8")
    raw = cbor2.dumps(tree)
    frame = zstandard.ZstdCompressor(level=level).compress(raw)
    return (
        MAGIC
        + b"\x00"
        + struct.pack("<I", len(header_json))
        + b"\x00" * 4
        + header_json
        + struct.pack("<II", len(raw), CODEC_ZSTD)
        + frame
    )


def read_container(path: str | Path) -> Container:
    return parse_container(Path(path).read_bytes())


def write_container(path: str | Path, header: dict, tree: object, level: int = 9) -> int:
    blob = build_container(header, tree, level=level)
    Path(path).write_bytes(blob)
    return len(blob)


# ---------------------------------------------------------------------------
# tree access
# ---------------------------------------------------------------------------


def _split(path: str) -> list[str]:
    parts = [part for part in path.split(".") if part]
    if not parts:
        raise ValueError("empty parameter path")
    return parts


def _step(node, part: str):
    if isinstance(node, list):
        try:
            return node[int(part)]
        except (IndexError, ValueError) as exc:
            raise KeyError(f"list index {part!r} is out of range") from exc
    if isinstance(node, dict):
        try:
            return node[part]
        except KeyError as exc:
            raise KeyError(f"no key {part!r}") from exc
    hint = " (module is sparse: plainParams is 'default')" if node == SPARSE_DEFAULT else ""
    raise KeyError(f"cannot descend into {type(node).__name__}{hint}")


def _assign(node, part: str, value) -> None:
    if isinstance(node, list):
        node[int(part)] = value
    elif isinstance(node, dict):
        node[part] = value
    else:
        raise KeyError(f"cannot write {part!r} into {type(node).__name__}")


def walk(tree, path: str):
    """Read a dotted path. Integer segments index lists.

    Example: ``FXRack0.FX.0.plainParams.kParamDrive``.
    """
    node = tree
    for part in _split(path):
        node = _step(node, part)
    return node


def put(tree, path: str, value) -> object:
    """Write a dotted path, creating missing sparse modules.

    A ``plainParams`` that holds the string ``"default"`` is replaced with an
    empty dict before the new key is written. Writing into the string would
    otherwise raise, and leaving it in place would discard the edit on load.
    """
    parts = _split(path)
    node = tree
    for part in parts[:-1]:
        child = _step(node, part)
        if child == SPARSE_DEFAULT:
            child = {}
            _assign(node, part, child)
        node = child
    _assign(node, parts[-1], value)
    return tree


def deep_merge(base, overlay):
    """Recursive merge. Dict keys present in one side only are kept.

    Lists and scalars are replaced wholesale by the overlay, which is what a
    preset conversion needs: the preset's arp and FX arrays are complete.
    """
    if isinstance(base, dict) and isinstance(overlay, dict):
        out = copy.deepcopy(base)
        for key, value in overlay.items():
            out[key] = deep_merge(out.get(key), value)
        return out
    return copy.deepcopy(overlay)


# ---------------------------------------------------------------------------
# preset conversion
# ---------------------------------------------------------------------------


def preset_to_state(
    preset_path: str | Path,
    template_path: str | Path,
    merge: bool = True,
    level: int = 9,
) -> bytes:
    """Convert a ``.SerumPreset`` into a Live ``ProcessorState`` blob.

    ``merge=True`` (the tested default) starts from a processor state captured
    from the installed Serum build, so every schema key the newer version
    expects exists, then overlays the preset's modules. The 14 preset-only
    keys are dropped and the product metadata comes from the template.

    A state written by an older Serum minor version can fail to restore
    (``VST3: Restore 1 failed``) and render silence. Capture the template from
    the same version you will render with.
    """
    preset = read_container(preset_path).tree
    template_container = read_container(template_path)
    template = template_container.tree
    if merge:
        if not isinstance(template, dict):
            raise TypeError("template state root is not a map")
        if not isinstance(preset, dict):
            raise TypeError("preset root is not a map")
        tree = deep_merge(template, preset)
        for key in PRESET_ONLY:
            tree.pop(key, None)
    else:
        if not isinstance(preset, dict):
            raise TypeError("preset root is not a map")
        tree = {key: value for key, value in preset.items() if key not in PRESET_ONLY}

    version = template_container.header.get("version", 10.0)
    product_version = template_container.header.get("productVersion", "2.1.4")
    tree.update(
        {
            "component": "processor",
            "product": "Serum2",
            "productVersion": product_version,
            "version": version,
        }
    )
    header = dict(template_container.header)
    header.update(
        {
            "component": "processor",
            "product": "Serum2",
            "productVersion": product_version,
            "version": version,
        }
    )
    return build_container(header, tree, level=level)


def fx_entry(chain_path: str | Path) -> dict:
    """One rack entry from a modern CBOR ``.SerumFX`` chain.

    Legacy zlib chains use Xfer's own binary tree, not CBOR, and are rejected
    rather than guessed at. Convert one in the Serum GUI if you need it.
    """
    container = read_container(chain_path)
    if container.codec != CODEC_ZSTD or not isinstance(container.tree, dict):
        raise ValueError("legacy zlib SerumFX is not supported; use a CBOR chain")
    entry = {key: value for key, value in container.tree.items() if key not in FX_META}
    if "type" not in entry:
        raise ValueError("SerumFX chain has no 'type' field")
    return entry


def add_fx(tree, chain_path: str | Path, rack: int = 0) -> None:
    """Append a ``.SerumFX`` chain to one of the three serum FX racks."""
    key = f"FXRack{rack}"
    if not isinstance(tree, dict) or key not in tree:
        raise KeyError(f"state has no {key}")
    tree[key].setdefault("FX", []).append(fx_entry(chain_path))


# ---------------------------------------------------------------------------
# Live set extraction
# ---------------------------------------------------------------------------


def state_from_als(path: str | Path, index: int = 0) -> tuple[bytes, bytes, str]:
    """Extract ``(processor_state, controller_state, device_name)`` from a set.

    The set is gzip-compressed XML. Devices are matched on the Serum 2 VST3
    ``Uid`` fields, never on a display name, because names are user-editable.
    """
    with gzip.open(path, "rb") as handle:
        root = ET.fromstring(handle.read())
    found: list[tuple[bytes, bytes, str]] = []
    for device in root.iter("PluginDevice"):
        info = device.find("PluginDesc/Vst3PluginInfo")
        if info is None:
            continue
        fields = [field.get("Value") for field in info.findall("Uid/*")]
        if fields != SERUM2_UID_FIELDS:
            continue
        preset = info.find("Preset/Vst3Preset")
        if preset is None:
            continue
        state = re.sub(r"\s+", "", preset.findtext("ProcessorState") or "")
        controller = re.sub(r"\s+", "", preset.findtext("ControllerState") or "")
        found.append((bytes.fromhex(state), bytes.fromhex(controller), device.findtext("Name") or ""))
    if not found:
        raise KeyError(f"no Serum 2 VST3 device in {path}")
    return found[index]


# ---------------------------------------------------------------------------
# reporting
# ---------------------------------------------------------------------------


def _plain(tree, module: str) -> dict:
    entry = tree.get(module) if isinstance(tree, dict) else None
    if not isinstance(entry, dict):
        return {}
    params = entry.get("plainParams")
    return params if isinstance(params, dict) else {}


def describe(tree) -> dict:
    """Summarise a state: modules, macros, macro routes, oscillators, FX."""
    if not isinstance(tree, dict):
        raise TypeError("Serum 2 CBOR root must be a map")

    macros = {f"Macro{i}": _plain(tree, f"Macro{i}").get("kParamValue", 0.0) for i in range(MACRO_COUNT)}

    routes = []
    for i in range(64):
        slot = tree.get(f"ModSlot{i}")
        if not isinstance(slot, dict):
            continue
        source = slot.get("source")
        if not isinstance(source, (list, tuple)) or not source:
            continue
        source_id = source[0] if isinstance(source[0], int) else None
        is_macro = source_id is not None and MACRO_SOURCE_BASE <= source_id < MACRO_SOURCE_BASE + MACRO_COUNT
        params = slot.get("plainParams")
        routes.append(
            {
                "slot": i,
                "source": list(source),
                "source_kind": "macro" if is_macro else "other",
                "macro": source_id - MACRO_SOURCE_BASE if is_macro else None,
                "destination": "{}{}.{}".format(
                    slot.get("destModuleTypeString", ""),
                    slot.get("destModuleID", ""),
                    slot.get("destModuleParamName", ""),
                ),
                "amount": params.get("kParamAmount") if isinstance(params, dict) else None,
            }
        )

    sparse = sorted(
        key
        for key, value in tree.items()
        if isinstance(value, dict) and value.get("plainParams") == SPARSE_DEFAULT
    )

    oscillators = []
    for i in range(5):
        entry = tree.get(f"Oscillator{i}")
        if not isinstance(entry, dict):
            continue
        wavetable = entry.get(f"WTOsc{i}")
        oscillators.append(
            {
                "id": i,
                "enabled": _plain(tree, f"Oscillator{i}").get("kParamEnable"),
                "wavetable": wavetable.get("relativePathToWT") if isinstance(wavetable, dict) else None,
            }
        )

    filters = []
    for i in range(2):
        entry = tree.get(f"VoiceFilter{i}")
        if not isinstance(entry, dict):
            continue
        params = entry.get("plainParams")
        item = {"id": i}
        if isinstance(params, dict):
            item.update(params)
        else:
            item["sparse"] = True
        filters.append(item)

    fx = {}
    for i in range(3):
        rack = tree.get(f"FXRack{i}")
        entries = rack.get("FX") if isinstance(rack, dict) else None
        fx[f"FXRack{i}"] = [entry.get("type") for entry in entries] if isinstance(entries, list) else []

    return {
        "modules": len(tree),
        "module_names": sorted(tree),
        "sparse_modules": sparse,
        "macros": macros,
        "macro_routes": routes,
        "oscillators": oscillators,
        "filters": filters,
        "fx": fx,
    }
