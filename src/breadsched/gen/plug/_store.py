"""Adding and removing breadlets: add-on packages kept for this computer account.

Breadlets beyond those shipped with BreadSched come as Python packages naming a
``register(manager)`` function under the ``breadsched.breadlets`` entry point. A
package installed into BreadSched's own Python (``pip install``) is loaded as it
always was; this module keeps the ones a person **adds** from a wheel file, so the
desktop's Preferences → Breadlets and ``breadsched breadlets add`` can add and
remove them without a Python of their own, in every way BreadSched is installed.

A package is checked before anything is kept (:func:`add_package`): a wheel of pure
Python (no compiled code), every file inside its own folder, no larger than
:data:`MOST_BYTES` unpacked, naming at least one breadlet, and taking no module name
something else already uses, so it cannot stand in for BreadSched or Python's own
modules. It is then loaded once on its own; one that fails to load, or registers no
breadlet, is refused and nothing of it is kept. Adding a breadlet runs its code, as
installing any program does, so a person adds only one they trust; the browser lists
breadlets but never adds one, as that would run code as the host's account.

Each added package has a folder in :func:`store_directory` and a line in its
``added.json``; :func:`load_added` loads them at start-up, after the built-in
breadlets and those installed into BreadSched's Python. Removing a package deletes
its folder and line and forgets its modules, so its breadlets are gone from the
registry at once (``PluginManager.reload``); code it had already run (a thread it
started, say) stops when BreadSched next starts.
"""

from __future__ import annotations

import hashlib
import importlib.util
import json
import re
import shutil
import sys
import zipfile
from dataclasses import asdict, dataclass, field
from datetime import date
from email.parser import Parser
from pathlib import Path, PurePosixPath
from typing import Any

from ._breadlets import ENTRY_POINT_GROUP, LoadProblem, register_point

__all__ = [
    "MOST_BYTES",
    "AddedPackage",
    "BreadletPackageError",
    "add_package",
    "added_packages",
    "load_added",
    "remove_package",
    "store_directory",
    "store_location",
]

#: The most a package may unpack to, so a small file cannot fill the disk.
MOST_BYTES = 64 * 1024 * 1024
_MANIFEST = "added.json"
#: Files that would be compiled code, which a breadlet may not carry.
_COMPILED = (".so", ".pyd", ".dll", ".dylib", ".exe")


class BreadletPackageError(ValueError):
    """A package that cannot be added or removed: ``code`` is the stable reason, for
    a program to act on, and the message says, in a sentence, what was found."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


@dataclass(frozen=True)
class AddedPackage:
    """One added breadlet package."""

    name: str
    version: str
    #: The breadlets it registers, as ``kind:id``.
    breadlets: tuple[str, ...] = ()
    #: The wheel it was added from, and that file's SHA-256.
    file: str = ""
    sha256: str = ""
    added: str = ""
    folder: str = field(default="", compare=False)

    @property
    def source(self) -> str:
        """How the registry names where its breadlets came from."""
        return f"added: {self.name} {self.version}"


def store_directory() -> Path:
    """Where this computer account's added breadlet packages are kept."""
    from ..utils.user_paths import data_directory

    return data_directory() / "breadlets"


def store_location() -> Path:
    """Where added packages are kept now, for a person to be shown."""
    return store_directory()


def _normalized(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


def _manifest(directory: Path) -> list[dict[str, Any]]:
    try:
        found = json.loads((directory / _MANIFEST).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    return [item for item in found if isinstance(item, dict)] if isinstance(found, list) else []


def _write_manifest(directory: Path, entries: list[dict[str, Any]]) -> None:
    directory.mkdir(parents=True, exist_ok=True)
    temporary = directory / f".{_MANIFEST}.part"
    temporary.write_text(json.dumps(entries, indent=2, sort_keys=True), encoding="utf-8")
    temporary.replace(directory / _MANIFEST)


def added_packages(directory: Path | None = None) -> list[AddedPackage]:
    """Every added package, by name."""
    folder = directory or store_directory()
    found = []
    for entry in _manifest(folder):
        name = str(entry.get("name", ""))
        if not name:
            continue
        found.append(
            AddedPackage(
                name=name,
                version=str(entry.get("version", "")),
                breadlets=tuple(str(item) for item in entry.get("breadlets", ())),
                file=str(entry.get("file", "")),
                sha256=str(entry.get("sha256", "")),
                added=str(entry.get("added", "")),
                folder=str(folder / _normalized(name)),
            )
        )
    return sorted(found, key=lambda item: item.name.lower())


# ------------------------------------------------------------------ checking


@dataclass
class _Wheel:
    name: str
    version: str
    members: list[zipfile.ZipInfo]
    top_level: set[str]


def _read_wheel(path: Path) -> _Wheel:
    """The package a wheel holds, refused unless it can only add breadlets."""
    if path.suffix.lower() != ".whl" or not zipfile.is_zipfile(path):
        raise BreadletPackageError(
            "breadlets.package.not_wheel", f"{path.name} is not a Python wheel (.whl)"
        )
    with zipfile.ZipFile(path) as archive:
        members = archive.infolist()
        total = 0
        top_level: set[str] = set()
        for member in members:
            parts = PurePosixPath(member.filename).parts
            if (
                member.filename.startswith(("/", "\\"))
                or ".." in parts
                or ":" in member.filename
                or "\\" in member.filename
            ):
                raise BreadletPackageError(
                    "breadlets.package.unsafe", f"{member.filename} would be written elsewhere"
                )
            if member.filename.lower().endswith(_COMPILED):
                raise BreadletPackageError(
                    "breadlets.package.compiled",
                    f"{member.filename} is compiled code; a breadlet is pure Python",
                )
            total += member.file_size
            if parts and not parts[0].endswith((".dist-info", ".data")):
                top_level.add(parts[0].removesuffix(".py"))
        if total > MOST_BYTES:
            raise BreadletPackageError(
                "breadlets.package.too_large",
                f"it unpacks to {total} bytes, more than {MOST_BYTES}",
            )
        info = [name for name in archive.namelist() if name.count("/") == 1]
        dist_info = {
            name.split("/")[0] for name in info if name.split("/")[0].endswith(".dist-info")
        }
        if len(dist_info) != 1:
            raise BreadletPackageError(
                "breadlets.package.not_wheel", f"{path.name} is not a Python wheel (.whl)"
            )
        folder = dist_info.pop()

        def text(name: str) -> str:
            try:
                return archive.read(f"{folder}/{name}").decode("utf-8")
            except KeyError:
                return ""

        metadata = Parser().parsestr(text("METADATA"))
        wheel = Parser().parsestr(text("WHEEL"))
        points = text("entry_points.txt")
    name, version = metadata.get("Name", ""), metadata.get("Version", "")
    if not name or not version:
        raise BreadletPackageError(
            "breadlets.package.not_wheel", f"{path.name} does not name its package and version"
        )
    if (wheel.get("Root-Is-Purelib", "") or "").strip().lower() != "true":
        raise BreadletPackageError(
            "breadlets.package.compiled", f"{name} is not pure Python; a breadlet must be"
        )
    if not re.search(rf"^\[{re.escape(ENTRY_POINT_GROUP)}\]\s*\n\s*[^\s\[]", points, re.MULTILINE):
        raise BreadletPackageError(
            "breadlets.package.no_breadlets",
            f"{name} names no breadlet (no {ENTRY_POINT_GROUP} entry point)",
        )
    if _normalized(name) == "breadsched":
        raise BreadletPackageError("breadlets.package.taken", "BreadSched itself is not a breadlet")
    return _Wheel(name, version, members, top_level)


def _taken_names(wheel: _Wheel, directory: Path) -> list[str]:
    """Module names the package would take that something else already uses."""
    replacing = Path(directory / _normalized(wheel.name)).resolve()
    taken = []
    for top in sorted(wheel.top_level):
        if not top.isidentifier():
            continue
        spec = importlib.util.find_spec(top) if top not in sys.modules else None
        module = sys.modules.get(top)
        origin = getattr(module, "__file__", None) if module is not None else (spec and spec.origin)
        if module is None and spec is None:
            continue
        if origin and replacing in Path(origin).resolve().parents:
            continue  # its own earlier version
        taken.append(top)
    return taken


def _trial(folder: Path, source: str) -> tuple[list[str], list[LoadProblem]]:
    """Load the package in ``folder`` on its own: the breadlets it registers, and why
    it failed if it did. Its modules are then forgotten, to be loaded from where the
    package is kept."""
    from ._manager import PluginManager

    trial = PluginManager()
    problems = _load_folder(trial, folder, source)
    _forget(folder)
    return [f"{plugin.category}:{plugin.id}" for plugin in trial.all()], problems


def _forget(folder: Path) -> None:
    """Take the package in ``folder`` off the import path and out of memory, so it is
    loaded afresh (or not at all) the next time it is asked for."""
    for name, module in list(sys.modules.items()):
        location = getattr(module, "__file__", None)
        if location and folder.resolve() in Path(location).resolve().parents:
            del sys.modules[name]
    while str(folder) in sys.path:
        sys.path.remove(str(folder))
    importlib.invalidate_caches()


def _load_folder(manager, folder: Path, source: str) -> list[LoadProblem]:
    from importlib import metadata

    if str(folder) not in sys.path:
        # Last, so BreadSched's and Python's own modules are always found first.
        sys.path.append(str(folder))
    problems: list[LoadProblem] = []
    for distribution in metadata.distributions(path=[str(folder)]):
        for point in distribution.entry_points.select(group=ENTRY_POINT_GROUP):
            problem = register_point(manager, point, source)
            if problem is not None:
                problems.append(problem)
    return problems


# ------------------------------------------------------------ adding, removing


def add_package(
    wheel_path: str | Path, directory: Path | None = None, *, replace: bool = False
) -> AddedPackage:
    """Check the wheel at ``wheel_path``, load it once on its own, and keep it.

    An added package of the same name is replaced only with ``replace``; refused,
    nothing is kept and anything already added stays as it was.
    """
    path = Path(wheel_path)
    store = directory or store_directory()
    wheel = _read_wheel(path)
    key = _normalized(wheel.name)
    entries = _manifest(store)
    existing = next((item for item in entries if _normalized(str(item.get("name"))) == key), None)
    if existing is not None and not replace:
        raise BreadletPackageError(
            "breadlets.package.exists",
            f"{wheel.name} {existing.get('version', '')} is already added",
        )
    taken = _taken_names(wheel, store)
    if taken:
        raise BreadletPackageError(
            "breadlets.package.taken",
            f"{wheel.name} would replace modules already in use: {', '.join(taken)}",
        )
    store.mkdir(parents=True, exist_ok=True)
    staging = store / f".adding-{key}"
    shutil.rmtree(staging, ignore_errors=True)
    try:
        with zipfile.ZipFile(path) as archive:
            for member in wheel.members:
                archive.extract(member, staging)
        added, problems = _trial(staging, f"added: {wheel.name} {wheel.version}")
        if problems:
            raise BreadletPackageError(
                "breadlets.package.failed", f"{wheel.name} did not load: {problems[0].reason}"
            )
        if not added:
            raise BreadletPackageError(
                "breadlets.package.no_breadlets", f"{wheel.name} registered no breadlet"
            )
        final = store / key
        shutil.rmtree(final, ignore_errors=True)
        staging.replace(final)
    finally:
        shutil.rmtree(staging, ignore_errors=True)
    record = AddedPackage(
        name=wheel.name,
        version=wheel.version,
        breadlets=tuple(added),
        file=path.name,
        sha256=hashlib.sha256(path.read_bytes()).hexdigest(),
        added=date.today().isoformat(),
        folder=str(store / key),
    )
    kept = [item for item in entries if _normalized(str(item.get("name"))) != key]
    stored = asdict(record)
    stored.pop("folder")
    stored["breadlets"] = list(record.breadlets)
    _write_manifest(store, [*kept, stored])
    return record


def remove_package(name: str, directory: Path | None = None) -> AddedPackage:
    """Remove the added package ``name``: its folder and its line in the manifest."""
    store = directory or store_directory()
    key = _normalized(name)
    found = next((item for item in added_packages(store) if _normalized(item.name) == key), None)
    if found is None:
        raise BreadletPackageError("breadlets.package.not_added", f"{name} is not an added package")
    folder = Path(found.folder)
    _forget(folder)
    shutil.rmtree(folder, ignore_errors=True)
    _write_manifest(
        store, [item for item in _manifest(store) if _normalized(str(item.get("name"))) != key]
    )
    return found


def load_added(manager, directory: Path | None = None) -> list[LoadProblem]:
    """Register the breadlets of every added package; one that fails is reported."""
    problems: list[LoadProblem] = []
    for package in added_packages(directory):
        folder = Path(package.folder)
        if not folder.is_dir():
            problems.append(LoadProblem(package.name, "its folder is missing; add it again"))
            continue
        problems += _load_folder(manager, folder, package.source)
    return problems
