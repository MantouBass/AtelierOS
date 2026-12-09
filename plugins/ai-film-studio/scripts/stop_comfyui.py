#!/usr/bin/env python3
"""Standalone command to unload VRAM and cleanly stop the local ComfyUI server."""

from __future__ import annotations

import sys
from pathlib import Path

SCRIPTS_DIR = Path(__file__).resolve().parent
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import comfy_service  # noqa: E402


def main() -> int:
    sys.argv = [sys.argv[0], "stop", *sys.argv[1:]]
    return comfy_service.main()


if __name__ == "__main__":
    raise SystemExit(main())
