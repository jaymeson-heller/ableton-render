"""Container and conversion tests for the Serum 2 state module.

Everything here is synthetic: the blobs are built in code with the same
primitive layout the real files use. No Serum preset, Live set or audio file is
needed, and nothing is rendered.
"""

from __future__ import annotations

import gzip
import json
import struct
import xml.etree.ElementTree as ET
import zlib

import cbor2
import pytest
import zstandard

from ableton_render import serum
from ableton_render.cli import main


def make_header(**overrides):
    header = {
        "component": "processor",
        "product": "Serum2",
        "productVersion": "2.1.4",
        "url": "https://xferrecords.com/",
        "vendor": "Xfer Records",
        "version": 10.0,
        "hash": "0" * 32,
    }
    header.update(overrides)
    return header


def make_tree():
    return {
        "Global0": {"plainParams": {"kParamMasterVolume": 0.8}},
        "VoiceFilter0": {
            "plainParams": {"kParamFreq": 0.5, "kParamReso": 20.0, "kParamType": "MgL24"}
        },
        "VoiceFilter1": {"plainParams": "default"},
        "Oscillator0": {
            "plainParams": {"kParamEnable": 1, "kParamVolume": 0.0},
            "WTOsc0": {
                "relativePathToWT": "Wavetables/Bass/Example.wav",
                "plainParams": {"kParamTablePos": 10.0, "kParamWarp": 0.0},
            },
        },
        "Macro0": {"name": "CUTOFF", "plainParams": {"kParamValue": 50.0}},
        "ModSlot0": {
            "source": [25, 0],
            "destModuleTypeString": "VoiceFilter",
            "destModuleID": 0,
            "destModuleParamName": "kParamFreq",
            "plainParams": {"kParamAmount": 100.0},
        },
        "ModSlot1": {
            "source": [6, 0],
            "destModuleTypeString": "VoiceFilter",
            "destModuleID": 0,
            "destModuleParamName": "kParamFreq",
            "plainParams": {"kParamAmount": 100.0},
        },
        "FXRack0": {"FX": []},
        "FXRack1": {"FX": []},
        "FXRack2": {"FX": []},
    }


def make_blob(header=None, tree=None):
    return serum.build_container(
        make_header() if header is None else header,
        make_tree() if tree is None else tree,
    )


def test_container_roundtrip():
    header = make_header()
    tree = make_tree()
    blob = serum.build_container(header, tree)
    container = serum.parse_container(blob)

    assert container.header == header
    assert container.tree == tree
    assert container.codec == serum.CODEC_ZSTD
    assert container.is_zstd
    assert container.payload_bytes == len(cbor2.dumps(tree))


def test_container_byte_layout():
    header = make_header()
    blob = make_blob(header=header)

    assert blob[:8] == b"XferJson"
    assert blob[8] == 0

    header_len = struct.unpack_from("<I", blob, 9)[0]
    assert struct.unpack_from("<I", blob, 13)[0] == 0
    assert json.loads(blob[17 : 17 + header_len].rstrip(b"\x00")) == header

    payload_len, codec = struct.unpack_from("<II", blob, 17 + header_len)
    assert codec == 2
    assert payload_len == len(cbor2.dumps(make_tree()))
    assert blob[17 + header_len + 8 :][:4] == b"\x28\xb5\x2f\xfd"


def test_rebuild_is_reparseable_and_deterministic():
    blob = make_blob()
    container = serum.parse_container(blob)
    rebuilt = serum.build_container(container.header, container.tree)
    again = serum.parse_container(rebuilt)

    assert again.header == container.header
    assert again.tree == container.tree
    assert serum.build_container(container.header, container.tree) == rebuilt


def test_set_nested_parameter_preserves_siblings():
    container = serum.parse_container(make_blob())
    serum.put(container.tree, "VoiceFilter0.plainParams.kParamFreq", 0.8)

    reparsed = serum.parse_container(
        serum.build_container(container.header, container.tree)
    )
    params = reparsed.tree["VoiceFilter0"]["plainParams"]
    assert params["kParamFreq"] == 0.8
    assert params["kParamReso"] == 20.0
    assert params["kParamType"] == "MgL24"
    assert reparsed.tree["Global0"] == {"plainParams": {"kParamMasterVolume": 0.8}}


def test_sparse_default_becomes_empty_dict():
    tree = make_tree()
    assert tree["VoiceFilter1"]["plainParams"] == "default"

    with pytest.raises(KeyError) as excinfo:
        serum.walk(tree, "VoiceFilter1.plainParams.kParamFreq")
    assert "sparse" in str(excinfo.value)

    serum.put(tree, "VoiceFilter1.plainParams.kParamFreq", 0.25)
    assert tree["VoiceFilter1"]["plainParams"] == {"kParamFreq": 0.25}

    reparsed = serum.parse_container(serum.build_container(make_header(), tree))
    assert reparsed.tree["VoiceFilter1"]["plainParams"] == {"kParamFreq": 0.25}


def test_sparse_default_nested_write_is_reachable():
    container = serum.parse_container(make_blob())
    serum.put(container.tree, "VoiceFilter1.plainParams.kParamType", "FlangeP")
    assert serum.walk(container.tree, "VoiceFilter1.plainParams.kParamType") == "FlangeP"


def test_put_indexes_lists():
    tree = make_tree()
    tree["FXRack0"]["FX"] = [{"type": 0, "plainParams": {"kParamDrive": 50.0}}]
    serum.put(tree, "FXRack0.FX.0.plainParams.kParamDrive", 30.0)
    assert tree["FXRack0"]["FX"][0]["plainParams"]["kParamDrive"] == 30.0


def test_deep_merge_keeps_both_sides():
    base = {"a": {"b": 1, "c": 2}, "list": [1, 2], "only_base": True}
    overlay = {"a": {"b": 9}, "list": [3]}

    merged = serum.deep_merge(base, overlay)
    assert merged == {"a": {"b": 9, "c": 2}, "list": [3], "only_base": True}
    assert base["a"]["b"] == 1
    assert overlay["a"] == {"b": 9}


def test_preset_to_state_merges_and_drops_preset_keys(tmp_path):
    preset = make_tree()
    preset.update(
        {
            "presetName": "Synthetic",
            "presetAuthor": "Nobody",
            "presetDescription": "test fixture",
            "fileType": "SerumPreset",
            "SerumGUI": {"zoom": 1.0},
            "Filter": {"mode": "legacy"},
        }
    )
    preset["VoiceFilter0"]["plainParams"]["kParamFreq"] = 0.9
    preset_header = make_header(version=9.0, productVersion="2.0.24")
    preset_header["fileType"] = "SerumPreset"

    template = {"Global0": {"plainParams": {"kParamMasterVolume": 0.8}}, "Extra": {}}
    preset_path = tmp_path / "preset.bin"
    template_path = tmp_path / "template.bin"
    preset_path.write_bytes(serum.build_container(preset_header, preset))
    template_path.write_bytes(serum.build_container(make_header(), template))

    converted = serum.parse_container(
        serum.preset_to_state(preset_path, template_path)
    )
    tree = converted.tree

    for key in ("presetName", "presetAuthor", "presetDescription", "fileType", "SerumGUI", "Filter"):
        assert key not in tree
    assert tree["Global0"] == {"plainParams": {"kParamMasterVolume": 0.8}}
    assert tree["Extra"] == {}
    assert tree["VoiceFilter0"]["plainParams"]["kParamFreq"] == 0.9
    assert tree["component"] == "processor"
    assert tree["productVersion"] == "2.1.4"
    assert tree["version"] == 10.0
    assert converted.header["productVersion"] == "2.1.4"
    assert converted.header["version"] == 10.0


def test_preset_to_state_no_merge_keeps_only_the_preset(tmp_path):
    preset = make_tree()
    preset["presetName"] = "Synthetic"
    preset_path = tmp_path / "preset.bin"
    template_path = tmp_path / "template.bin"
    preset_path.write_bytes(serum.build_container(make_header(version=9.0), preset))
    template_path.write_bytes(
        serum.build_container(make_header(), {"TemplateOnly": {"plainParams": {}}})
    )

    converted = serum.parse_container(
        serum.preset_to_state(preset_path, template_path, merge=False)
    )
    assert "TemplateOnly" not in converted.tree
    assert "presetName" not in converted.tree
    assert converted.tree["VoiceFilter0"]["plainParams"]["kParamFreq"] == 0.5
    assert converted.header["version"] == 10.0


def test_macros_report_classifies_routes():
    container = serum.parse_container(make_blob())
    info = serum.describe(container.tree)

    assert info["macros"]["Macro0"] == 50.0
    assert len(info["macro_routes"]) == 2

    macro_route = info["macro_routes"][0]
    assert macro_route["source"] == [25, 0]
    assert macro_route["source_kind"] == "macro"
    assert macro_route["macro"] == 0
    assert macro_route["destination"] == "VoiceFilter0.kParamFreq"
    assert macro_route["amount"] == 100.0

    other_route = info["macro_routes"][1]
    assert other_route["source"] == [6, 0]
    assert other_route["source_kind"] == "other"
    assert other_route["macro"] is None

    assert info["sparse_modules"] == ["VoiceFilter1"]
    assert info["modules"] == len(make_tree())
    assert info["filters"][0]["kParamType"] == "MgL24"
    assert info["filters"][1] == {"id": 1, "sparse": True}


def test_fx_entry_strips_metadata_and_appends(tmp_path):
    chain = {
        "type": 0,
        "fileType": "SerumFX",
        "product": "Serum2",
        "version": 2.002,
        "FXDistortion": {"plainParams": {"kParamDrive": 49.6, "kParamMode": "kDownsample"}},
        "flex": [{}, {}],
    }
    chain_path = tmp_path / "chain.bin"
    chain_path.write_bytes(serum.build_container({"fileType": "SerumFX"}, chain))

    entry = serum.fx_entry(chain_path)
    assert entry["type"] == 0
    assert entry["FXDistortion"]["plainParams"]["kParamMode"] == "kDownsample"
    for key in serum.FX_META:
        assert key not in entry

    container = serum.parse_container(make_blob())
    serum.add_fx(container.tree, chain_path)
    reparsed = serum.parse_container(
        serum.build_container(container.header, container.tree)
    )
    assert reparsed.tree["FXRack0"]["FX"] == [entry]
    assert reparsed.tree["FXRack1"]["FX"] == []


def test_legacy_zlib_payload_is_readable():
    tree = make_tree()
    raw = cbor2.dumps(tree)
    header = json.dumps(make_header(), separators=(",", ":")).encode()
    blob = (
        serum.MAGIC
        + b"\x00"
        + struct.pack("<I", len(header))
        + b"\x00" * 4
        + header
        + struct.pack("<II", len(raw), serum.CODEC_ZLIB)
        + zlib.compress(raw)
    )
    container = serum.parse_container(blob)
    assert container.tree == tree
    assert not container.is_zstd


def test_bad_container_is_rejected():
    with pytest.raises(ValueError, match="too short"):
        serum.parse_container(b"XferJson")

    with pytest.raises(ValueError, match="magic"):
        serum.parse_container(b"NotXferJson" + b"\x00" * 32)

    header = b"{}"
    truncated = (
        serum.MAGIC
        + b"\x00"
        + struct.pack("<I", 100)
        + b"\x00" * 4
        + header
        + b"\x00" * 8
    )
    with pytest.raises(ValueError, match="header length"):
        serum.parse_container(truncated)


def test_unknown_payload_codec_is_rejected():
    header = b"{}"
    blob = (
        serum.MAGIC
        + b"\x00"
        + struct.pack("<I", len(header))
        + b"\x00" * 4
        + header
        + struct.pack("<II", 4, 2)
        + b"\x00\x01\x02\x03"
    )
    with pytest.raises(ValueError, match="payload codec"):
        serum.parse_container(blob)


def test_parse_container_accepts_a_trailing_nul_in_the_header():
    header = make_header()
    raw_header = json.dumps(header, separators=(",", ":")).encode() + b"\x00"
    tree = make_tree()
    raw = cbor2.dumps(tree)
    blob = (
        serum.MAGIC
        + b"\x00"
        + struct.pack("<I", len(raw_header))
        + b"\x00" * 4
        + raw_header
        + struct.pack("<II", len(raw), 2)
        + zstandard.ZstdCompressor().compress(raw)
    )
    assert serum.parse_container(blob).header == header


def test_cli_set_and_state_roundtrip(tmp_path, capsys):
    source = tmp_path / "state.bin"
    out = tmp_path / "edited.bin"
    source.write_bytes(make_blob())

    assert main(["serum", "set", str(source), "VoiceFilter0.plainParams.kParamFreq", "0.42", "-o", str(out)]) == 0
    assert serum.walk(serum.read_container(out).tree, "VoiceFilter0.plainParams.kParamFreq") == 0.42

    capsys.readouterr()
    assert main(["serum", "state", str(out)]) == 0
    report = json.loads(capsys.readouterr().out)
    assert report["macros"]["Macro0"] == 50.0
    assert report["header"]["productVersion"] == "2.1.4"
    assert report["payload_bytes"] > 0


def test_cli_set_can_force_a_string(tmp_path):
    source = tmp_path / "state.bin"
    out = tmp_path / "edited.bin"
    source.write_bytes(make_blob())

    assert main(["serum", "set", str(source), "VoiceFilter0.plainParams.kParamType", "1234", "--string", "-o", str(out)]) == 0
    assert serum.walk(serum.read_container(out).tree, "VoiceFilter0.plainParams.kParamType") == "1234"


def test_cli_macros_and_errors(tmp_path, capsys):
    source = tmp_path / "state.bin"
    source.write_bytes(make_blob())

    assert main(["serum", "macros", str(source)]) == 0
    report = json.loads(capsys.readouterr().out)
    assert report["macro_routes"][0]["macro"] == 0

    assert main(["serum", "state", str(tmp_path / "missing.bin")]) == 1
    assert "error:" in capsys.readouterr().err


def _als_with_serum(state: bytes, controller: bytes, uid_fields) -> bytes:
    root = ET.Element("LiveSet")
    device = ET.SubElement(ET.SubElement(root, "Devices"), "PluginDevice")
    ET.SubElement(device, "Name").text = "Renamed by the user"
    info = ET.SubElement(ET.SubElement(device, "PluginDesc"), "Vst3PluginInfo")
    uid = ET.SubElement(info, "Uid")
    for value in uid_fields:
        ET.SubElement(uid, "Field", {"Value": value})
    vst3 = ET.SubElement(ET.SubElement(info, "Preset"), "Vst3Preset")
    ET.SubElement(vst3, "ProcessorState").text = state.hex()
    ET.SubElement(vst3, "ControllerState").text = controller.hex()
    return gzip.compress(ET.tostring(root))


def test_state_from_als_matches_on_uid_not_name(tmp_path):
    state = make_blob()
    controller = serum.build_container({"component": "controller"}, {"pages": 1})
    als = tmp_path / "donor.als"
    als.write_bytes(_als_with_serum(state, controller, serum.SERUM2_UID_FIELDS))

    extracted, extracted_controller, name = serum.state_from_als(als)
    assert extracted == state
    assert extracted_controller == controller
    assert name == "Renamed by the user"


def test_state_from_als_ignores_other_plugins(tmp_path):
    als = tmp_path / "donor.als"
    als.write_bytes(_als_with_serum(b"\x00\x01", b"", ["1", "2", "3", "4"]))
    with pytest.raises(KeyError, match="no Serum 2"):
        serum.state_from_als(als)
