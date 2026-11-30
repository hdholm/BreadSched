"""The packaged guide: an overview, with its command-line section, plus desktop and
browser parts (#181).

Every part is reachable from every interface, and the parts refer to each other,
so a link that names a missing part or heading would strand a reader. These tests
keep every internal link resolvable.
"""

from __future__ import annotations

import re

import pytest

from breadsched.user_guide import (
    GUIDE_PARTS,
    GuideLink,
    guide_part,
    heading_slug,
    read_guide,
    resolve_link,
)

_LINK = re.compile(r"(?<!!)\[([^]]+)]\(([^)]+)\)")
_HEADING = re.compile(r"^#{1,6}\s+(.+)$", re.MULTILINE)


def _without_code(markdown: str) -> str:
    return re.sub(r"```.*?```", "", markdown, flags=re.DOTALL)


def _anchors(part_id: str) -> set[str]:
    return {heading_slug(h) for h in _HEADING.findall(_without_code(read_guide(part_id)))}


def test_every_part_is_packaged_and_titled():
    assert [part.id for part in GUIDE_PARTS] == ["overview", "desktop", "web"]
    for part in GUIDE_PARTS:
        text = read_guide(part.id)
        assert text.startswith("# "), part.id
        assert len(text) > 1500, part.id
    with pytest.raises(KeyError):
        guide_part("missing")


@pytest.mark.parametrize("part", [part.id for part in GUIDE_PARTS])
def test_every_internal_link_names_an_existing_part_and_heading(part):
    links = _LINK.findall(_without_code(read_guide(part)))
    assert links, part
    for _text, href in links:
        target = resolve_link(href, part)
        if target.external is not None:
            assert target.external.startswith("https://"), href
            continue
        assert target.part is not None
        if target.anchor is not None:
            assert target.anchor in _anchors(target.part), f"{part}: {href}"


def test_each_interface_part_links_to_the_overview_and_the_other_parts():
    for part in ("desktop", "web"):
        links = [resolve_link(href, part) for _t, href in _LINK.findall(read_guide(part))]
        assert {"overview", "desktop", "web"} - {part} <= {link.part for link in links}, part
        # The command line is a section of the overview, and each part points there.
        assert GuideLink("overview", "command-line") in links, part


def test_links_resolve_the_same_way_from_any_file():
    assert resolve_link("guide/web.md#categorization-rules", "overview") == GuideLink(
        "web", "categorization-rules"
    )
    assert resolve_link("../USER_GUIDE.md", "web") == GuideLink("overview", None)
    assert resolve_link("#plan", "overview") == GuideLink("overview", "plan")
    assert resolve_link("https://example.org/x", "web") == GuideLink(
        None, None, "https://example.org/x"
    )
    assert heading_slug("Plan and projection") == "plan-and-projection"
    assert heading_slug("Keep GnuCash and BreadSched side by side") == (
        "keep-gnucash-and-breadsched-side-by-side"
    )


def test_the_command_line_prints_and_lists_the_parts(capsys):
    import json

    from breadsched.cli.main import main

    assert main(["guide"]) == 0
    assert capsys.readouterr().out.startswith("# BreadSched User Guide")
    assert main(["guide", "--list", "--json"]) == 0
    listed = json.loads(capsys.readouterr().out)
    assert [item["part"] for item in listed] == ["overview", "desktop", "web"]
    with pytest.raises(SystemExit):
        main(["guide", "cli"])  # the command line is the overview's section now
    assert main(["guide", "web", "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["title"] == "Browser"


def test_every_help_topic_names_a_heading_in_both_interface_parts():
    from breadsched.user_guide import HELP_TOPICS, help_target

    for topic in HELP_TOPICS:
        for interface in ("desktop", "web"):
            part, anchor = help_target(topic, interface)
            assert part == interface
            assert anchor in _anchors(part), (topic, interface)
    with pytest.raises(KeyError):
        help_target("no-such-topic", "web")
    with pytest.raises(KeyError):
        help_target("csv-import", "overview")


def test_every_help_button_uses_a_known_topic_and_every_topic_is_used():
    """Both interfaces' Help buttons name topics from the one shared table."""
    from pathlib import Path

    from breadsched.user_guide import HELP_TOPICS

    root = Path(__file__).resolve().parent.parent / "src" / "breadsched"
    gtk = set()
    for path in (root / "gui").rglob("*.py"):
        # A dialog names its topic with the frame it starts from (``frame``).
        gtk |= set(
            re.findall(r'(?:help_row|help_button|frame)\("([\w-]+)"\)', path.read_text("utf-8"))
        )
    scripts = "\n".join(path.read_text("utf-8") for path in (root / "web" / "static").glob("*.js"))
    web = set(re.findall(r'helpButton\("([\w-]+)"\)', scripts))
    web |= set(re.findall(r'helpHeading\([^;]*?, "([\w-]+)"\)', scripts))
    views = re.search(r"const VIEW_HELP = \{(.*?)\};", scripts, re.DOTALL)
    assert views is not None
    web |= set(re.findall(r':\s*"([\w-]+)"', views.group(1)))
    assert gtk and web
    assert gtk <= set(HELP_TOPICS) and web <= set(HELP_TOPICS)
    assert gtk | web == set(HELP_TOPICS)


def _command_line_section() -> str:
    text = read_guide("overview")
    return text.split("\n## Command line\n", 1)[1].split("\n## ", 1)[0]


def _commands(section: str) -> list[list[str]]:
    """The ``breadsched`` commands in a section's ``bash`` blocks, as argv."""
    import shlex

    commands: list[list[str]] = []
    for block in re.findall(r"```bash\n(.*?)```", section, re.DOTALL):
        for command in block.replace("\\\n", " ").splitlines():
            argv = shlex.split(command, comments=True)
            if argv:
                assert argv[0] == "breadsched", command
                commands.append(argv[1:])
    return commands


def test_every_command_in_the_command_line_section_exists_with_its_options():
    """Each command the overview shows parses with the installed parser."""
    from breadsched.cli.main import build_parser

    parser = build_parser()
    commands = _commands(_command_line_section())
    assert {argv[0] for argv in commands if not argv[0].startswith("-")} >= {
        "guide", "init", "sample", "verify", "migrate", "backup", "restore", "gui", "web",
        "serve", "users", "password", "two-step", "token", "share", "import", "gnucash",
        "export", "gnucash-writeback", "attachment-folders", "quotes", "breadlets", "report",
    }  # fmt: skip
    for argv in commands:
        if argv != ["--version"]:
            parser.parse_args(argv)  # an unknown command or option exits


def test_the_book_commands_run_as_written(tmp_path, monkeypatch, capsys):
    """Create, check, back up, and restore a book exactly as the overview shows."""
    from breadsched.cli.main import main

    monkeypatch.chdir(tmp_path)
    section = _command_line_section()
    recover = section.split("\n### Create, check, and recover a book\n", 1)[1]
    commands = _commands(recover.split("\n### ", 1)[0])
    assert [argv[0] for argv in commands] == [
        "init", "sample", "verify", "migrate", "backup", "restore", "--version",
    ]  # fmt: skip
    for argv in commands:
        assert main(argv) == 0, argv
    assert (tmp_path / "restored-household.breadsched").is_file()
    assert "Created household.breadsched" in capsys.readouterr().out
