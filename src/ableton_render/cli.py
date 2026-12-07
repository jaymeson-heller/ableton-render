"""Command line entry point: ``ableton-render serum ...``.

The render worker itself is shell and Swift (``bin/``). This CLI covers the
Serum 2 side, which is pure Python: read, inspect, edit and convert
``XferJson`` state containers.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from . import __version__
from . import serum


def _coerce(text: str, force_string: bool = False):
    if force_string:
        return text
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        return text


def _dump(obj) -> str:
    return json.dumps(obj, indent=1, default=str)


def _cmd_state(args) -> int:
    container = serum.read_container(args.file)
    if args.full:
        print(_dump(container.tree))
        return 0
    info = serum.describe(container.tree)
    info["header"] = container.header
    info["codec"] = "zstd" if container.is_zstd else container.codec
    info["payload_bytes"] = container.payload_bytes
    print(_dump(info))
    return 0


def _cmd_decode(args) -> int:
    container = serum.read_container(args.file)
    text = _dump(container.tree)
    if args.out:
        Path(args.out).write_text(text)
        print(f"{len(text)} chars -> {args.out}")
    else:
        print(text)
    return 0


def _cmd_get(args) -> int:
    container = serum.read_container(args.file)
    print(_dump(serum.walk(container.tree, args.path)))
    return 0


def _cmd_set(args) -> int:
    container = serum.read_container(args.file)
    value = _coerce(args.value, force_string=args.string)
    serum.put(container.tree, args.path, value)
    size = serum.write_container(args.out, container.header, container.tree, level=args.level)
    print(f"{size} bytes -> {args.out}")
    return 0


def _cmd_preset_to_state(args) -> int:
    blob = serum.preset_to_state(
        args.preset,
        args.template,
        merge=not args.no_merge,
        level=args.level,
    )
    Path(args.out).write_bytes(blob)
    print(f"{len(blob)} bytes -> {args.out}")
    return 0


def _cmd_add_fx(args) -> int:
    container = serum.read_container(args.file)
    serum.add_fx(container.tree, args.chain, rack=args.rack)
    size = serum.write_container(args.out, container.header, container.tree, level=args.level)
    print(f"{size} bytes -> {args.out}")
    return 0


def _cmd_macros(args) -> int:
    container = serum.read_container(args.file)
    info = serum.describe(container.tree)
    print(_dump({"macros": info["macros"], "macro_routes": info["macro_routes"]}))
    return 0


def _cmd_from_als(args) -> int:
    state, controller, name = serum.state_from_als(args.file, index=args.index)
    Path(args.out).write_bytes(state)
    print(f"{len(state)} bytes ({name or 'Serum 2'}) -> {args.out}")
    if args.controller_out:
        Path(args.controller_out).write_bytes(controller)
        print(f"{len(controller)} controller bytes -> {args.controller_out}")
    return 0


def _level(value: str) -> int:
    level = int(value)
    if not 1 <= level <= 19:
        raise argparse.ArgumentTypeError("zstd level must be 1..19")
    return level


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="ableton-render",
        description="Offline tools for Ableton Live renders and Serum 2 state.",
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    commands = parser.add_subparsers(dest="command", required=True)

    live = commands.add_parser(
        "live",
        help="render worker helpers (informational)",
        description="The render worker is driven by bin/worker-up.sh and bin/worker-export.sh.",
    )
    live.set_defaults(func=_cmd_live)

    serum_parser = commands.add_parser("serum", help="Serum 2 state tools")
    actions = serum_parser.add_subparsers(dest="action", required=True)

    p = actions.add_parser("state", help="summarise a state or preset file")
    p.add_argument("file")
    p.add_argument("--full", action="store_true", help="print the whole CBOR tree")
    p.set_defaults(func=_cmd_state)

    p = actions.add_parser("decode", help="write the CBOR tree as JSON")
    p.add_argument("file")
    p.add_argument("-o", "--out")
    p.set_defaults(func=_cmd_decode)

    p = actions.add_parser("get", help="read one dotted parameter path")
    p.add_argument("file")
    p.add_argument("path")
    p.set_defaults(func=_cmd_get)

    p = actions.add_parser("set", help="write one dotted parameter path")
    p.add_argument("file")
    p.add_argument("path")
    p.add_argument("value", help="JSON scalar when it parses, otherwise a string")
    p.add_argument("-o", "--out", required=True)
    p.add_argument("--string", action="store_true", help="treat the value as a string")
    p.add_argument("--level", type=_level, default=9, help="zstd level (default 9)")
    p.set_defaults(func=_cmd_set)

    p = actions.add_parser(
        "preset-to-state",
        help="convert a .SerumPreset into a Live processor state",
    )
    p.add_argument("preset")
    p.add_argument("template", help="processor state captured from the target Serum build")
    p.add_argument("-o", "--out", required=True)
    p.add_argument("--no-merge", action="store_true", help="keep only the preset tree")
    p.add_argument("--level", type=_level, default=9, help="zstd level (default 9)")
    p.set_defaults(func=_cmd_preset_to_state)

    p = actions.add_parser("add-fx", help="append a CBOR .SerumFX chain to a state")
    p.add_argument("file")
    p.add_argument("chain")
    p.add_argument("-o", "--out", required=True)
    p.add_argument("--rack", type=int, choices=(0, 1, 2), default=0)
    p.add_argument("--level", type=_level, default=9, help="zstd level (default 9)")
    p.set_defaults(func=_cmd_add_fx)

    p = actions.add_parser("macros", help="report macro values and mod-matrix routes")
    p.add_argument("file")
    p.set_defaults(func=_cmd_macros)

    p = actions.add_parser("from-als", help="extract a state from a Live set")
    p.add_argument("file")
    p.add_argument("-o", "--out", required=True)
    p.add_argument("--index", type=int, default=0, help="which Serum 2 device (default 0)")
    p.add_argument("--controller-out")
    p.set_defaults(func=_cmd_from_als)

    return parser


def _cmd_live(args) -> int:
    print(
        "Live rendering is not a Python command.\n"
        "  bin/build-ax.sh\n"
        "  bin/worker-up.sh path/to/copy.als\n"
        "  bin/worker-export.sh <pid> main 16 main-out out/\n"
        "See docs/render-worker.md."
    )
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return args.func(args)
    except (OSError, ValueError, KeyError, TypeError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
