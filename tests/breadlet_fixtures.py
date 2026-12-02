"""Breadlet packages as wheel files, for adding and removing them in tests.

``make_wheel`` writes a small pure-Python wheel naming a ``register(manager)`` under
the ``breadsched.breadlets`` entry point, as a breadlet someone publishes would.
Its report breadlet returns a document saying hello, so a test can run it.
"""

from __future__ import annotations

import zipfile
from pathlib import Path

__all__ = ["make_wheel"]

MODULE = """
from breadsched.gen.plug import REPORT, Plugin
from breadsched.plugins.export.report_layout import Paragraph, ReportDocument, Section


def _hello(book, options, today):
    return ReportDocument("{title}", "", (Section((Paragraph("Hello from {module}"),)),))


def register(manager):
    manager.register(Plugin("{plugin}", "{title}", REPORT, _hello, "Says hello"))
"""


def make_wheel(
    folder: Path,
    name: str = "hello-breadlet",
    version: str = "1.0",
    *,
    module: str = "hello_breadlet",
    plugin: str = "hello",
    title: str = "Hello",
    body: str | None = None,
    extra: dict[str, bytes] | None = None,
    entry_points: bool = True,
    purelib: bool = True,
) -> Path:
    """A wheel of the package ``name``; ``body`` replaces its module's code."""
    dist = f"{name.replace('-', '_')}-{version}"
    path = folder / f"{dist}-py3-none-any.whl"
    code = body if body is not None else MODULE.format(title=title, module=module, plugin=plugin)
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr(f"{module}/__init__.py", code)
        archive.writestr(
            f"{dist}.dist-info/METADATA",
            f"Metadata-Version: 2.1\nName: {name}\nVersion: {version}\n",
        )
        archive.writestr(
            f"{dist}.dist-info/WHEEL",
            f"Wheel-Version: 1.0\nRoot-Is-Purelib: {'true' if purelib else 'false'}\n"
            "Tag: py3-none-any\n",
        )
        if entry_points:
            archive.writestr(
                f"{dist}.dist-info/entry_points.txt",
                f"[breadsched.breadlets]\n{plugin} = {module}:register\n",
            )
        for member, content in (extra or {}).items():
            archive.writestr(member, content)
        archive.writestr(f"{dist}.dist-info/RECORD", "")
    return path
