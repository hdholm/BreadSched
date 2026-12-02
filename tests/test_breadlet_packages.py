"""Adding and removing breadlet packages (``gen.plug._store``).

A breadlet someone publishes is a pure-Python wheel naming a ``register(manager)``
under the ``breadsched.breadlets`` entry point. Adding it checks it, loads it once on
its own, and keeps it for this computer account; the registry then lists its
breadlets as added, and removing it takes them away. A package that could do more
than add breadlets, or that does not load, is refused and nothing of it is kept.
"""

from __future__ import annotations

from datetime import date

import pytest
from breadlet_fixtures import make_wheel

from breadsched.gen.plug import (
    REPORT,
    BreadletPackageError,
    PluginManager,
    _store,
    add_package,
    added_packages,
    remove_package,
)


@pytest.fixture(autouse=True)
def fresh_registry():
    yield
    for package in added_packages():
        remove_package(package.name)
    PluginManager.reload()


def test_an_added_package_lists_its_breadlets_and_removing_it_takes_them_away(tmp_path):
    wheel = make_wheel(tmp_path)
    added = add_package(wheel)
    assert (added.name, added.version, added.breadlets) == (
        "hello-breadlet",
        "1.0",
        ("report:hello",),
    )
    assert [item.name for item in added_packages()] == ["hello-breadlet"]

    manager = PluginManager.reload()
    plugin = manager.get(REPORT, "hello")
    assert plugin is not None and plugin.source == "added: hello-breadlet 1.0"
    document = plugin.produce(None, {}, date(2026, 1, 1))
    assert "Hello from hello_breadlet" in document.text()

    removed = remove_package("hello-breadlet")
    assert removed.name == "hello-breadlet"
    assert added_packages() == []
    assert PluginManager.reload().get(REPORT, "hello") is None
    assert not (_store.store_directory() / "hello-breadlet").exists()


def test_a_newer_version_replaces_the_old_only_when_asked(tmp_path):
    add_package(make_wheel(tmp_path, version="1.0"))
    newer = make_wheel(tmp_path, version="2.0", title="Hello again")
    with pytest.raises(BreadletPackageError) as caught:
        add_package(newer)
    assert caught.value.code == "breadlets.package.exists"
    assert add_package(newer, replace=True).version == "2.0"
    assert [item.version for item in added_packages()] == ["2.0"]
    assert PluginManager.reload().get(REPORT, "hello").name == "Hello again"


@pytest.mark.parametrize(
    ("build", "code"),
    [
        (lambda folder: folder / "notes.txt", "breadlets.package.not_wheel"),
        (lambda folder: make_wheel(folder, entry_points=False), "breadlets.package.no_breadlets"),
        (lambda folder: make_wheel(folder, purelib=False), "breadlets.package.compiled"),
        (
            lambda folder: make_wheel(folder, extra={"hello_breadlet/fast.so": b"\0"}),
            "breadlets.package.compiled",
        ),
        (
            lambda folder: make_wheel(folder, extra={"../escape.py": b""}),
            "breadlets.package.unsafe",
        ),
        (
            lambda folder: make_wheel(folder, module="json", plugin="json"),
            "breadlets.package.taken",
        ),
        (
            lambda folder: make_wheel(
                folder, body="def register(manager):\n    raise OSError('no')\n"
            ),
            "breadlets.package.failed",
        ),
        (
            lambda folder: make_wheel(folder, body="def register(manager):\n    pass\n"),
            "breadlets.package.no_breadlets",
        ),
    ],
)
def test_a_package_that_could_do_more_than_add_breadlets_is_refused(tmp_path, build, code):
    path = build(tmp_path)
    if path.suffix == ".txt":
        path.write_text("not a wheel")
    with pytest.raises(BreadletPackageError) as caught:
        add_package(path)
    assert caught.value.code == code
    # Nothing of it is kept, and nothing of it stays loaded.
    assert added_packages() == []
    store = _store.store_directory()
    assert not store.exists() or [item.name for item in store.iterdir()] in ([], ["added.json"])
    assert not (tmp_path.parent / "escape.py").exists()


def test_a_package_whose_folder_is_gone_is_reported_not_fatal(tmp_path):
    import shutil

    added = add_package(make_wheel(tmp_path))
    shutil.rmtree(added.folder)
    manager = PluginManager.reload()
    assert [problem.name for problem in manager.problems] == ["hello-breadlet"]
    assert manager.get(REPORT, "hello") is None


def test_removing_a_package_not_added_says_so():
    with pytest.raises(BreadletPackageError) as caught:
        remove_package("nothing-here")
    assert caught.value.code == "breadlets.package.not_added"
