"""Operational companion for rendering Ableton Live sets and driving Serum 2
state offline.

The package has two jobs:

``ableton_render.serum``
    Parse, edit and convert Serum 2 ``XferJson`` containers (factory
    ``.SerumPreset`` files and the ``ProcessorState`` blob stored in a Live set)
    without Serum, a GUI, or the internet.

``bin/``
    Shell and Swift tools that launch an isolated Live worker and drive
    ``Export Audio/Video`` through the macOS accessibility tree.

Nothing here renders audio by itself. Live has no command line renderer; see
``docs/render-worker.md`` for what the worker does instead and which parts are
measured.
"""

__version__ = "0.1.0"

__all__ = ["__version__"]
