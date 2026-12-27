#!/usr/bin/env python3
"""Compare the Flatpak manifest's GNOME runtime with the newest one Flathub supports.

Flathub publishes a new ``org.gnome.Platform`` branch with each GNOME release, every
six months, and stops supporting the oldest a year after it appeared. Run this before
a release (CONTRIBUTING.md, Releases); ``.github/workflows/gnome-runtime.yml`` runs it
weekly and opens a pull request when the manifest is behind.

Usage: python3 scripts/flatpak_runtime.py [--update]

It asks the ``flathub`` remote of the ``flatpak`` command. The exit code is 0 when the
manifest names the newest supported runtime (or ``--update`` made it so), 1 when it is
behind, and 2 when the answer could not be had.
"""

from __future__ import annotations

import argparse
import re
import subprocess
import sys
from pathlib import Path

MANIFEST = Path(__file__).resolve().parents[1] / "org.breadsched.BreadSched.json"
RUNTIMES = ("org.gnome.Platform", "org.gnome.Sdk")
_VERSION = re.compile(r'("runtime-version"\s*:\s*")([^"]+)(")')

#: ``--all`` lists end-of-life branches too, whose options say so.
QUERY = (
    "flatpak",
    "remote-ls",
    "--user",
    "--runtime",
    "--all",
    "--arch=x86_64",
    "--columns=application,branch,options",
    "flathub",
)


def newest_supported(listing: str) -> str | None:
    """The newest numbered GNOME branch with both a runtime and an SDK, not end-of-life."""
    branches: dict[str, set[int]] = {name: set() for name in RUNTIMES}
    for line in listing.splitlines():
        name, branch, options = (*line.split("\t"), "", "")[:3]
        if name in branches and branch.isdecimal() and "eol" not in options:
            branches[name].add(int(branch))
    supported = set.intersection(*branches.values())
    return str(max(supported)) if supported else None


def manifest_version(text: str) -> str:
    match = _VERSION.search(text)
    if match is None:
        raise ValueError("the manifest names no runtime-version")
    return match[2]


def with_version(text: str, version: str) -> str:
    """The manifest naming ``version``, with nothing else changed."""
    return _VERSION.sub(rf"\g<1>{version}\g<3>", text, count=1)


def main(argv: list[str] | None = None, *, manifest: Path = MANIFEST) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--update", action="store_true", help="write the newest version")
    options = parser.parse_args(argv)
    try:
        listing = subprocess.run(QUERY, check=True, capture_output=True, text=True).stdout
    except (OSError, subprocess.CalledProcessError) as exc:
        print(f"cannot list Flathub's runtimes: {exc}", file=sys.stderr)
        print(getattr(exc, "stderr", None) or "", file=sys.stderr)
        return 2
    newest = newest_supported(listing)
    if newest is None:
        print("Flathub listed no supported GNOME runtime", file=sys.stderr)
        return 2
    text = manifest.read_text(encoding="utf-8")
    current = manifest_version(text)
    if current.isdecimal() and int(current) >= int(newest):
        print(f"GNOME {current} is the newest supported runtime")
        return 0
    if options.update:
        manifest.write_text(with_version(text, newest), encoding="utf-8")
        print(f"GNOME {current} -> {newest}")
        return 0
    print(f"the manifest builds on GNOME {current}; Flathub's newest is {newest}")
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
