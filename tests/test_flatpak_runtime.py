"""The Flatpak's GNOME runtime is compared with Flathub's, and updated by one line."""

from __future__ import annotations

import importlib.util
import json
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
_SPEC = importlib.util.spec_from_file_location(
    "flatpak_runtime", ROOT / "scripts" / "flatpak_runtime.py"
)
assert _SPEC is not None and _SPEC.loader is not None
runtime = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(runtime)

EOL = "eol=The GNOME 49 runtime is no longer supported as of October 18, 2026."


def _listing(platform: dict[str, str], sdk: dict[str, str]) -> str:
    """Lines as ``flatpak remote-ls`` prints them, among other runtimes."""
    lines = ["org.freedesktop.Platform\t25.08\t", "org.gnome.Platform.Locale\t99\t"]
    for name, branches in (("org.gnome.Platform", platform), ("org.gnome.Sdk", sdk)):
        lines += [f"{name}\t{branch}\t{options}" for branch, options in branches.items()]
    return "\n".join(lines) + "\n"


def test_the_newest_supported_runtime_is_numbered_and_not_end_of_life():
    both = {"3.38": "", "9": "", "49": EOL, "50": "", "51": "", "master": ""}
    assert runtime.newest_supported(_listing(both, both)) == "51"
    # A runtime whose SDK is not published yet cannot be built on.
    assert runtime.newest_supported(_listing(both | {"52": ""}, both)) == "51"
    assert runtime.newest_supported(_listing({"49": EOL}, {"49": EOL})) is None
    # Without options, flatpak leaves the last column out.
    assert runtime.newest_supported("org.gnome.Platform\t51\norg.gnome.Sdk\t51\n") == "51"


@pytest.fixture
def manifest(tmp_path: Path, monkeypatch) -> Path:
    text = (ROOT / "org.breadsched.BreadSched.json").read_text(encoding="utf-8")
    path = tmp_path / "manifest.json"
    path.write_text(runtime.with_version(text, "49"), encoding="utf-8")
    both = {"49": EOL, "50": "", "51": ""}

    def answer(command, **_options):
        assert command[:2] == ("flatpak", "remote-ls")
        return subprocess.CompletedProcess(command, 0, stdout=_listing(both, both), stderr="")

    monkeypatch.setattr(runtime.subprocess, "run", answer)
    return path


def test_an_outdated_manifest_is_reported_and_left_alone(manifest, capsys):
    before = manifest.read_text(encoding="utf-8")
    assert runtime.main([], manifest=manifest) == 1
    assert "GNOME 49; Flathub's newest is 51" in capsys.readouterr().out
    assert manifest.read_text(encoding="utf-8") == before


def test_update_changes_only_the_runtime_version(manifest):
    before = manifest.read_text(encoding="utf-8")
    assert runtime.main(["--update"], manifest=manifest) == 0
    after = manifest.read_text(encoding="utf-8")
    assert json.loads(after) == json.loads(before) | {"runtime-version": "51"}
    changed = [a for a, b in zip(after.splitlines(), before.splitlines(), strict=True) if a != b]
    assert changed == ['  "runtime-version": "51",']
    assert runtime.main([], manifest=manifest) == 0


def test_no_answer_from_flathub_is_a_failure_not_up_to_date(manifest, monkeypatch):
    before = manifest.read_text(encoding="utf-8")

    def fail(command, **_options):
        raise subprocess.CalledProcessError(1, command, stderr="no such remote")

    monkeypatch.setattr(runtime.subprocess, "run", fail)
    assert runtime.main(["--update"], manifest=manifest) == 2
    empty = subprocess.CompletedProcess((), 0, stdout="", stderr="")
    monkeypatch.setattr(runtime.subprocess, "run", lambda *_args, **_options: empty)
    assert runtime.main(["--update"], manifest=manifest) == 2
    assert manifest.read_text(encoding="utf-8") == before


def test_the_workflow_proposes_an_update_and_never_merges():
    path = ROOT / ".github" / "workflows" / "gnome-runtime.yml"
    workflow = path.read_text(encoding="utf-8")
    assert "schedule:" in workflow and "workflow_dispatch:" in workflow
    assert "scripts/flatpak_runtime.py --update" in workflow
    assert "gh pr create --base main" in workflow and "gh pr merge" not in workflow
    # A version already proposed, even one closed unmerged, is not proposed again.
    assert "--state all" in workflow
    assert workflow.index("gh pr list") < workflow.index("git push")
    releases = (ROOT / "CONTRIBUTING.md").read_text(encoding="utf-8").split("\n## Releases", 1)[1]
    assert "1. build the Flatpak on the newest GNOME runtime" in releases


def test_scripts_that_drive_gtk_record_a_crash():
    for name in ("flatpak_gtk_smoke", "flatpak_desktop_checks", "windows_desktop_checks"):
        script = (ROOT / "scripts" / f"{name}.py").read_text(encoding="utf-8")
        body = script.split("\ndef main(", 1)[1]
        assert body.index("faulthandler.enable(") < body.index("from breadsched"), name
