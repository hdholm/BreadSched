import hashlib
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path
from xml.etree import ElementTree

import pytest

from breadsched import APP_ID, __version__
from breadsched.gen.db.migrations import MIN_SUPPORTED_SCHEMA_VERSION
from breadsched.gen.db.sqlite import SCHEMA_VERSION

_SCRIPT = Path(__file__).resolve().parents[1] / "scripts/check_release_notes.py"
_SPEC = importlib.util.spec_from_file_location("check_release_notes", _SCRIPT)
assert _SPEC is not None and _SPEC.loader is not None
_MODULE = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(_MODULE)
validate_release_notes = _MODULE.validate_release_notes


def test_flatpak_build_input_uses_the_app_id_and_excludes_local_state():
    manifest = json.loads(Path(f"{APP_ID}.json").read_text(encoding="utf-8"))
    assert manifest["id"] == APP_ID
    assert manifest["command"] == "breadsched-gtk"
    assert manifest["runtime"] == "org.gnome.Platform"
    assert manifest["sdk"] == "org.gnome.Sdk"
    (source,) = manifest["modules"][-1]["sources"]
    assert source["type"] == "dir" and source["path"] == "."
    assert {".git", ".venv", "build", "dist"} <= set(source["skip"])
    assert "--filesystem=host" not in manifest["finish-args"]
    assert "--filesystem=home" not in manifest["finish-args"]
    workflow = Path(".github/workflows/ci.yml").read_text(encoding="utf-8")
    assert "flatpak install --user --noninteractive local-breadsched" in workflow
    assert "flatpak run --user --command=breadsched" in workflow
    assert "flatpak run --user --unshare=network --command=breadsched" in workflow
    assert "run_offline backup" in workflow and "run_offline restore" in workflow
    assert 'test -f "$marker"' in workflow
    assert '"already open for writing"' in workflow


def _notes() -> str:
    return f"""\
# BreadSched {__version__}

Application version: `{__version__}`
Native schema version: `{SCHEMA_VERSION}`
Supported native schemas: `{MIN_SUPPORTED_SCHEMA_VERSION}–{SCHEMA_VERSION}`

## Upgrade and rollback

Back up first.

## Verified artifacts

Check SHA256SUMS.
"""


def test_current_release_notes_are_valid(tmp_path: Path):
    tag = f"v{__version__}"
    path = tmp_path / f"{tag}.md"
    path.write_text(_notes(), encoding="utf-8")

    assert validate_release_notes(tag, path) == []


def _unreleased_entries() -> list[str]:
    """The changelog's entries under ``## Unreleased``."""
    text = Path("CHANGELOG.md").read_text(encoding="utf-8")
    section = text.split("## Unreleased", 1)[1].split("\n## ", 1)[0]
    return [line for line in section.splitlines() if line.startswith("- ")]


def test_checked_in_release_notes_are_valid():
    """The notes of the version being released must describe it exactly.

    Once released, ``main`` keeps that version until the next release is prepared,
    and work after it is recorded under Unreleased. Its notes then describe the
    published release, as the release workflow treats an already tagged version: a
    later schema is not theirs to name, though they must still be complete notes.
    """
    tag = f"v{__version__}"
    notes = Path("docs/releases") / f"{tag}.md"
    if notes.exists():
        problems = validate_release_notes(tag, notes)
        if _unreleased_entries():
            problems = [problem for problem in problems if "schema" not in problem]
        assert problems == []
    assert [path.name for path in Path("docs/releases").glob("v0.*.md")] == []


def test_released_notes_still_name_a_schema_once_later_work_begins(tmp_path: Path):
    """Only the schema lines are let go after a release; a missing heading is not."""
    tag = f"v{__version__}"
    notes = tmp_path / f"{tag}.md"
    notes.write_text(f"# BreadSched {__version__}\n\nApplication version: `{__version__}`\n")
    problems = [p for p in validate_release_notes(tag, notes) if "schema" not in p]
    assert any("Upgrade and rollback" in problem for problem in problems)


def test_the_version_is_a_calendar_version_and_names_its_stage():
    from datetime import date

    from breadsched import RELEASE_STAGE

    match = re.fullmatch(
        r"(20\d{2})\.([1-9]|1[0-2])\.([1-9]|[12]\d|3[01])\.(0|[1-9]\d*)", __version__
    )
    assert match, __version__
    date(*(int(part) for part in match.groups()[:3]))
    assert RELEASE_STAGE in {"beta", "stable"}
    workflow = Path(".github/workflows/release.yml").read_text(encoding="utf-8")
    assert "from breadsched import RELEASE_STAGE" in workflow


def test_release_notes_must_match_the_application_and_schema(tmp_path: Path):
    path = tmp_path / "v0.0.0.md"
    path.write_text("# incomplete", encoding="utf-8")

    problems = validate_release_notes("v0.0.0", path)

    assert any("does not match application version" in problem for problem in problems)
    assert any("Native schema version" in problem for problem in problems)
    assert any("Upgrade and rollback" in problem for problem in problems)


def test_release_smoke_compares_the_installed_version_with_the_source():
    """The wheel check follows the schema; a hard-coded window stopped every release."""
    workflow = Path(".github/workflows/release.yml").read_text(encoding="utf-8")
    preparation = workflow.split("\n  publish:\n", 1)[0]
    smoke = preparation.split("      - name: Build and smoke-test release artifacts", 1)[1]
    smoke = smoke.split("\n      - name:", 1)[0]

    assert "from breadsched.versioning import version_summary" in smoke
    assert '[[ "$actual" != "$expected" ]]' in smoke
    assert smoke.index("expected=$(") < smoke.index('pip install "${GITHUB_WORKSPACE}"/dist/*.whl')
    assert "native schema 7" not in workflow and "supports 6–7" not in workflow
    for schema in range(1, 100):
        assert f"native schema {schema}" not in smoke, schema


def test_release_builds_and_tests_the_windows_installer_from_the_tested_commit():
    workflow = Path(".github/workflows/release.yml").read_text(encoding="utf-8")
    windows = workflow.split("\n  windows-installer:\n", 1)[1].split("\n  sign-installer:\n", 1)[0]
    publication = workflow.split("\n  publish:\n", 1)[1]

    assert "needs: prepare" in windows and "runs-on: windows-latest" in windows
    assert "contents: write" not in windows
    assert "persist-credentials: false" in windows and "ref: main" in windows
    verify = windows.index("(git rev-parse HEAD) -ne $env:TESTED_SHA")
    assert verify < windows.index("packaging/windows/build-installer.sh")
    assert './packaging/windows/test-installer.ps1 $installer -Previous "$previous"' in windows
    assert windows.index("fetch-previous.ps1 $env:VERSION") < windows.index("test-installer.ps1")
    assert "GH_TOKEN: ${{ github.token }}" in windows
    stage = windows.index("./packaging/windows/stage-release.ps1 $installer release-installer")
    assert windows.index("test-installer.ps1") < stage
    assert "BreadSched-$env:VERSION-setup.exe" in windows
    assert "name: release-installer" in windows
    assert (
        "needs: [prepare, windows-installer, verify-signed-installer, flatpak-bundle, "
        "linux-packages]" in publication
    )
    assert "|| 'release-installer' }}" in publication
    assert '"installer/BreadSched-${VERSION}-setup.exe" \\' in publication
    assert "test-installer.ps1" not in publication and "build-installer" not in publication


def test_release_builds_and_installs_the_flatpak_bundle_from_the_tested_commit():
    workflow = Path(".github/workflows/release.yml").read_text(encoding="utf-8")
    bundle = workflow.split("\n  flatpak-bundle:\n", 1)[1].split("\n  linux-packages:\n", 1)[0]
    publication = workflow.split("\n  publish:\n", 1)[1]

    assert "needs: prepare" in bundle and "contents: write" not in bundle
    assert "persist-credentials: false" in bundle and "ref: main" in bundle
    verify = bundle.index('test "$(git rev-parse HEAD)" = "$TESTED_SHA"')
    assert verify < bundle.index("flatpak-builder --user")
    assert "--runtime-repo=https://dl.flathub.org/repo/flathub.flatpakrepo" in bundle
    install = bundle.index('flatpak install --user --noninteractive --bundle "$bundle"')
    assert install < bundle.index("sha256sum --check")
    assert "name: release-flatpak" in bundle
    assert "name: release-flatpak" in publication
    assert '"flatpak/BreadSched-${VERSION}.flatpak" \\' in publication
    assert "flatpak-builder" not in publication


def test_release_workflow_sets_an_annotated_tag_identity():
    workflow = Path(".github/workflows/release.yml").read_text(encoding="utf-8")

    assert '-f tag="$TAG" -f message="BreadSched $TAG"' in workflow
    assert '-f object="$CANDIDATE_SHA" -f type=commit' in workflow
    assert '-f ref="refs/tags/$TAG" -f sha="$tag_object"' in workflow


def test_release_selection_skips_a_version_already_tagged_elsewhere():
    """A later commit keeping a released version must not fail the release run."""
    workflow = Path(".github/workflows/release.yml").read_text(encoding="utf-8")
    preparation, _publication = workflow.split("\n  publish:\n", 1)
    selection = preparation.split("      - name: Select an explicitly documented release", 1)[1]
    selection = selection.split("\n      - name:", 1)[0]

    skip = selection.index('git rev-parse -q --verify "refs/tags/${tag}^{commit}"')
    assert selection.index("git fetch origin main --tags") < skip
    assert selection.index('if [[ "$tagged" != "$(git rev-parse HEAD)" ]]; then') > skip
    assert 'echo "selected=false" >> "$GITHUB_OUTPUT"' in selection[skip:]
    assert skip < selection.index('echo "selected=true" >> "$GITHUB_OUTPUT"')


def test_release_write_job_does_not_execute_checked_out_code():
    workflow = Path(".github/workflows/release.yml").read_text(encoding="utf-8")
    preparation, publication = workflow.split("\n  publish:\n", 1)

    assert "permissions:\n  contents: read" in preparation
    assert "github.event.workflow_run.event == 'push'" in preparation
    assert "head_repository.full_name == github.repository" in preparation
    assert "ref: main" in preparation
    assert "persist-credentials: false" in preparation
    assert 'test "$(git rev-parse HEAD)" = "$TESTED_SHA"' in preparation
    assert preparation.index("Require the tested main checkout") < preparation.index(
        "Select an explicitly documented release"
    )
    assert "contents: write" in publication
    assert "actions/checkout" not in publication
    assert "python -m build" not in publication
    assert "python -m pip install" not in publication
    assert "Validate transferred files without executing them" in publication
    assert 'git/ref/heads/main" --jq' in publication


def test_ci_jobs_use_read_only_repository_token():
    workflow = Path(".github/workflows/ci.yml").read_text(encoding="utf-8")

    assert "permissions:\n  contents: read\n\njobs:" in workflow
    assert "contents: write" not in workflow


@pytest.mark.skipif(sys.platform == "win32", reason="release validation runs on Linux")
def test_release_publisher_treats_artifacts_as_fixed_name_data(tmp_path: Path):
    workflow = Path(".github/workflows/release.yml").read_text(encoding="utf-8")
    section = workflow.split("      - name: Validate transferred files without executing them", 1)[
        1
    ]
    lines = []
    for line in section.split("        run: |\n", 1)[1].splitlines():
        if not line:
            lines.append("")
            continue
        if not line.startswith("          "):
            break
        lines.append(line[10:])
    script = "\n".join(lines)

    version = "2026.11.10.0"
    tag = f"v{version}"
    root = tmp_path / "release-inputs"
    dist = root / "dist"
    notes = root / "docs" / "releases"
    dist.mkdir(parents=True)
    notes.mkdir(parents=True)
    (notes / f"{tag}.md").write_text("release notes", encoding="utf-8")
    names = (f"breadsched-{version}-py3-none-any.whl", f"breadsched-{version}.tar.gz")
    for name in names:
        (dist / name).write_bytes(name.encode())
    (root / "SHA256SUMS").write_text(
        "".join(f"{hashlib.sha256(name.encode()).hexdigest()}  {name}\n" for name in names),
        encoding="utf-8",
    )
    setup = f"BreadSched-{version}-setup.exe"
    installer = root / "installer"
    installer.mkdir()
    (installer / setup).write_bytes(b"installer")
    setup_line = f"{hashlib.sha256(b'installer').hexdigest()}  {setup}\n"
    (installer / f"{setup}.sha256").write_text(setup_line, encoding="utf-8")
    bundle = f"BreadSched-{version}.flatpak"
    flatpak = root / "flatpak"
    flatpak.mkdir()
    (flatpak / bundle).write_bytes(b"bundle")
    bundle_line = f"{hashlib.sha256(b'bundle').hexdigest()}  {bundle}\n"
    (flatpak / f"{bundle}.sha256").write_text(bundle_line, encoding="utf-8")
    linux = root / "linux"
    linux.mkdir()
    packages = [f"breadsched_{version}_all.deb", f"breadsched-{version}-1.noarch.rpm"]
    for package in packages:
        (linux / package).write_bytes(package.encode())
        digest = hashlib.sha256(package.encode()).hexdigest()
        (linux / f"{package}.sha256").write_text(f"{digest}  {package}\n", encoding="utf-8")

    def validate() -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            ["bash", "-e", "-c", script],
            cwd=tmp_path,
            env={**os.environ, "VERSION": version, "TAG": tag},
            text=True,
            capture_output=True,
            check=False,
        )

    assert validate().returncode == 0, validate().stderr
    # The published SHA256SUMS then covers the wheel, sdist, installer, bundle, and
    # Linux packages.
    published = (root / "SHA256SUMS").read_text(encoding="utf-8").splitlines()
    assert [line.split("  ")[1] for line in published] == [*names, setup, bundle, *packages]
    (root / "SHA256SUMS").write_text("\n".join(published[:2]) + "\n", encoding="utf-8")

    # A tampered installer or bundle, a Windows-style checksum line, or a stray file
    # is refused.
    (installer / setup).write_bytes(b"tampered")
    assert validate().returncode != 0
    (installer / setup).write_bytes(b"installer")
    (installer / f"{setup}.sha256").write_text(setup_line.replace("  ", " *"), encoding="utf-8")
    assert validate().returncode != 0
    (installer / f"{setup}.sha256").write_text(setup_line, encoding="utf-8")
    (flatpak / bundle).write_bytes(b"tampered")
    assert validate().returncode != 0
    (flatpak / bundle).write_bytes(b"bundle")
    (linux / packages[0]).write_bytes(b"tampered")
    assert validate().returncode != 0
    (linux / packages[0]).write_bytes(packages[0].encode())
    (linux / "other.deb").write_bytes(b"x")
    assert validate().returncode != 0
    (linux / "other.deb").unlink()
    (root / "SHA256SUMS").write_text("\n".join(published[:2]) + "\n", encoding="utf-8")
    (installer / "other.exe").write_bytes(b"x")
    assert validate().returncode != 0
    (installer / "other.exe").unlink()
    (root / "SHA256SUMS").write_text("\n".join(published[:2]) + "\n", encoding="utf-8")
    assert validate().returncode == 0
    # Each accepted run appends the installer and bundle lines; start the next cases
    # clean.
    (root / "SHA256SUMS").write_text("\n".join(published[:2]) + "\n", encoding="utf-8")

    extra = dist / "unexpected.whl"
    extra.write_bytes(b"extra")
    assert validate().returncode != 0
    extra.unlink()
    wheel = dist / names[0]
    wheel.unlink()
    wheel.symlink_to(notes / f"{tag}.md")
    assert validate().returncode != 0


@pytest.mark.skipif(sys.platform == "win32", reason="release publish step runs on Linux")
def test_release_workflow_marks_every_stage_but_stable_as_a_prerelease():
    workflow = Path(".github/workflows/release.yml").read_text(encoding="utf-8")
    command = workflow.split("      - name: Publish release and verified artifacts", 1)[1]
    assert "VERSION: ${{ needs.prepare.outputs.version }}" in workflow
    script = command.split("          release_flags=()\n", 1)[1]
    lines = ["release_flags=()"]
    for line in script.splitlines():
        if not line.startswith("          "):
            break
        lines.append(line[10:])
    shell = "\n".join(lines).replace("gh release create", "printf '%s\\n' gh release create")
    assert "STAGE: ${{ needs.prepare.outputs.stage }}" in workflow
    version = "2026.11.10.0"
    for stage, prerelease in (("beta", True), ("stable", False)):
        result = subprocess.run(
            ["bash", "-c", shell],
            env={
                "VERSION": version,
                "STAGE": stage,
                "TAG": f"v{version}",
                "NOTES": "notes.md",
                "GITHUB_REPOSITORY": "test/repo",
            },
            text=True,
            capture_output=True,
            check=True,
        )
        assert ("--prerelease" in result.stdout) is prerelease


def test_release_packages_the_tested_wheel_as_deb_and_rpm():
    workflow = Path(".github/workflows/release.yml").read_text(encoding="utf-8")
    job = workflow.split("\n  linux-packages:\n", 1)[1].split("\n  publish:\n", 1)[0]
    assert "needs: prepare" in job and "contents: write" not in job
    assert "image: ubuntu:24.04" in job and "image: fedora:latest" in job
    assert "persist-credentials: false" in job and "ref: main" in job
    verify = job.index('test "$(git rev-parse HEAD)" = "$TESTED_SHA"')
    assert verify < job.index("packaging/linux/build-package.sh")
    # The package is built from the release's own tested wheel, installed, and checked.
    assert 'wheel="release-inputs/dist/breadsched-${VERSION}-py3-none-any.whl"' in job
    assert job.index("build-package.sh") < job.index("smoke-test.sh")
    # build-package.sh prints an absolute path; "./$file" broke the 0.2.0a258 release.
    assert 'apt-get install -y "$file"' in job and 'dnf install -y "$file"' in job
    assert '"./$file"' not in job
    assert "name: release-linux-${{ matrix.format }}" in job
    publication = workflow.split("\n  publish:\n", 1)[1]
    assert '"linux/breadsched_${VERSION}_all.deb" \\' in publication
    assert '"linux/breadsched-${VERSION}-1.noarch.rpm" SHA256SUMS' in publication


def test_ci_installs_and_removes_both_linux_packages():
    workflow = Path(".github/workflows/ci.yml").read_text(encoding="utf-8")
    job = workflow.split("\n  linux-packages:\n", 1)[1].split("\n  windows-installer:\n", 1)[0]
    assert "format: deb" in job and "format: rpm" in job
    assert "apt-get install -y ./packages/*.deb" in job
    assert "dnf install -y ./packages/*.rpm" in job
    assert "packaging/linux/smoke-test.sh" in job
    assert "test ! -e /usr/lib/breadsched" in job


@pytest.mark.parametrize("package_format", ["deb", "rpm"])
def test_linux_packages_remove_the_bytecode_python_writes(tmp_path, package_format):
    """Removing a package must leave nothing in /usr/lib/breadsched.

    Running BreadSched as root writes __pycache__ directories the package does not
    own, so neither dpkg nor rpm would delete them, and the directory stayed
    behind after `dnf remove` (CI caught it for the rpm). Each package compiles
    after installing and deletes the caches before removal.
    """
    tool = {"deb": "dpkg-deb", "rpm": "rpmbuild"}[package_format]
    if shutil.which(tool) is None:
        pytest.skip(f"{tool} is not installed; the Linux package CI jobs build and remove both")
    # A private copy of the tree: concurrent builds would share ./build otherwise.
    tree = tmp_path / "tree"
    tree.mkdir()
    for name in ("pyproject.toml", "README.md", "LICENSE", "MANIFEST.in"):
        if Path(name).exists():
            shutil.copy2(name, tree / name)
    shutil.copytree("src", tree / "src", ignore=shutil.ignore_patterns("__pycache__", "*.egg-info"))
    subprocess.run(
        [sys.executable, "-m", "pip", "wheel", "-q", "--no-deps", "-w", str(tmp_path), str(tree)],
        check=True,
        capture_output=True,
    )
    [wheel] = tmp_path.glob("breadsched-*.whl")
    built = subprocess.run(
        [
            "bash",
            "packaging/linux/build-package.sh",
            package_format,
            str(wheel),
            str(tmp_path / "out"),
        ],
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()
    # The release job installs exactly this path, so it must stand on its own.
    assert Path(built).is_absolute() and Path(built).is_file()
    if package_format == "deb":
        control = tmp_path / "control"
        subprocess.run(["dpkg-deb", "-e", built, str(control)], check=True)
        install = (control / "postinst").read_text(encoding="utf-8")
        removal = (control / "prerm").read_text(encoding="utf-8")
    else:
        scripts = subprocess.run(
            ["rpm", "-qp", "--scripts", built], check=True, capture_output=True, text=True
        ).stdout
        install = scripts.split("postinstall scriptlet", 1)[1].split("scriptlet", 1)[0]
        removal = scripts.split("preuninstall scriptlet", 1)[1]
        # Only a full removal clears the caches; an upgrade keeps the directory.
        assert "$1 -eq 0" in removal
    assert "python3 -m compileall -q /usr/lib/breadsched" in install
    assert "find /usr/lib/breadsched -name __pycache__" in removal and "rm -rf" in removal


def test_workflows_use_artifact_actions_that_run_on_node_24():
    """upload-artifact@v4 and download-artifact@v4 run on the deprecated Node 20."""
    for workflow in Path(".github/workflows").glob("*.yml"):
        text = workflow.read_text(encoding="utf-8")
        assert "actions/upload-artifact@v4" not in text, workflow
        assert "actions/download-artifact@v4" not in text, workflow
    release = Path(".github/workflows/release.yml").read_text(encoding="utf-8")
    assert release.count("actions/upload-artifact@v7") == 7
    assert release.count("actions/download-artifact@v8") == 7


def _release_job(name: str) -> str:
    """One job of the release workflow, up to the next job."""
    workflow = Path(".github/workflows/release.yml").read_text(encoding="utf-8")
    body = workflow.split(f"\n  {name}:\n", 1)[1]
    return re.split(r"\n  (?:# |[a-z-]+:\n)", body, maxsplit=1)[0]


def test_signing_keeps_the_token_away_from_repository_code():
    signing = _release_job("sign-installer")
    workflow = Path(".github/workflows/release.yml").read_text(encoding="utf-8")

    assert "environment: release-signing" in signing
    assert workflow.count("secrets.SIGNPATH_API_TOKEN") == 1
    assert "secrets.SIGNPATH_API_TOKEN" in signing
    assert "actions/checkout" not in signing and "run:" not in signing
    assert "write" not in signing
    assert re.search(r"signpath/github-action-submit-signing-request@[0-9a-f]{40}\n", signing)
    assert "vars.SIGNPATH_ORGANIZATION_ID != ''" in signing


def test_the_signed_installer_is_verified_before_it_runs_and_checksummed_last():
    verified = _release_job("verify-signed-installer")

    steps = [
        verified.index("(git rev-parse HEAD) -ne $env:TESTED_SHA"),
        verified.index('verify-signature.ps1 $installer "SignPath Foundation"'),
        verified.index("test-installer.ps1 $installer"),
        verified.index("stage-release.ps1 $installer"),
        verified.index("name: release-installer-signed"),
    ]
    assert steps == sorted(steps)
    assert "secrets." not in verified and "write" not in verified


def test_a_release_is_never_published_unsigned_once_signing_is_on():
    """Evaluate the publish condition for each result the signing jobs can have."""
    condition = _release_job("publish").split("    if: >-\n", 1)[1].split("    runs-on:", 1)[0]
    expression = " ".join(condition.split()).replace("!cancelled()", "True")
    expression = expression.replace("vars.SIGNPATH_ORGANIZATION_ID != ''", "signing")
    expression = expression.replace("needs.prepare.outputs.selected", "'true'")
    expression = re.sub(r"needs\.verify-signed-installer\.result", "verified", expression)
    expression = re.sub(r"needs\.[a-z-]+\.result", "other", expression)
    expression = expression.replace("&&", "and").replace("||", "or")

    def publishes(signing: bool, verified: str, other: str = "success") -> bool:
        return bool(eval(expression, {}, locals()))  # noqa: S307 - our own workflow's text

    assert publishes(True, "success") and publishes(False, "skipped")
    for result in ("skipped", "failure", "cancelled"):
        assert not publishes(True, result), result
    assert not publishes(True, "success", other="failure")
    assert not publishes(False, "skipped", other="failure")


def test_signpath_accepts_only_the_installer_the_workflow_submits():
    """The configuration's names agree with the workflow and the installer's own details."""
    root = ElementTree.parse("packaging/windows/signpath-artifact-configuration.xml").getroot()
    space = {"s": "http://signpath.io/artifact-configuration/v1"}
    [parameter] = root.findall("s:parameters/s:parameter", space)
    [program] = root.findall("s:zip-file/s:pe-file", space)
    signing = _release_job("sign-installer")
    script = Path("packaging/windows/breadsched.nsi").read_text(encoding="utf-8")

    assert parameter.get("name") == "version" and parameter.get("required") == "true"
    assert 'version: "${{ needs.prepare.outputs.version }}"' in signing
    assert program.get("path") == "BreadSched-${version}-setup.exe"
    assert program.find("s:authenticode-sign", space) is not None
    assert '!define APP "BreadSched"' in script and program.get("product-name") == "BreadSched"
    assert 'VIAddVersionKey "ProductName" "${APP}"' in script
    assert 'VIAddVersionKey "ProductVersion" "${VERSION}"' in script
