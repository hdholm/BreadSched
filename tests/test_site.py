"""The website builds, and every link and anchor on it leads somewhere."""

from __future__ import annotations

import importlib.util
import re
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent


def _builder():
    spec = importlib.util.spec_from_file_location("build_site", ROOT / "scripts/build_site.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    # A dataclass looks its module up by name while it is being defined.
    sys.modules.setdefault("build_site", module)
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def site(tmp_path_factory):
    output = tmp_path_factory.mktemp("site") / "_site"
    _builder().build(output)
    return output


def test_every_page_is_built(site):
    pages = {path.relative_to(site).as_posix() for path in site.rglob("*.html")}
    assert pages == {
        "index.html",
        "money-basics.html",
        "privacy.html",
        "guide/overview.html",
        "guide/desktop.html",
        "guide/web.html",
        "guide/changelog.html",
        "guide/roadmap.html",
        "search.html",
    }
    assert (site / "style.css").is_file() and (site / "images/favicon.png").is_file()
    assert (site / ".nojekyll").is_file()


def test_every_internal_link_and_anchor_resolves(site):
    ids = {
        page: set(re.findall(r'id="([^"]+)"', page.read_text(encoding="utf-8")))
        for page in site.rglob("*.html")
    }
    broken = []
    for page in ids:
        for ref in re.findall(r'(?:href|src)="([^"]+)"', page.read_text(encoding="utf-8")):
            if re.match(r"^[a-z]+:", ref):
                continue
            if ref.startswith("pagefind/"):
                continue  # written by Pagefind when the site is indexed (see below)
            path, _, anchor = ref.partition("#")
            target = (page.parent / path).resolve() if path else page
            if not target.exists():
                broken.append((page.name, ref))
            elif anchor and target.suffix == ".html" and anchor not in ids[target]:
                broken.append((page.name, ref))
    assert broken == []


def test_the_pages_load_nothing_from_elsewhere(site):
    """Only the Search page runs a script, Pagefind's own from this site."""
    for page in site.rglob("*.html"):
        text = page.read_text(encoding="utf-8")
        assert not re.search(r'<(?:link|script)[^>]+(?:href|src)="https?:', text), page
        if page.name != "search.html":
            assert "<script" not in text, page
    search = (site / "search.html").read_text(encoding="utf-8")
    assert re.findall(r'<script src="([^"]+)"', search) == ["pagefind/pagefind-ui.js"]


def test_every_guide_page_has_a_search_box_that_needs_no_script(site):
    for name in ("overview", "desktop", "web", "changelog", "roadmap"):
        page = (site / f"guide/{name}.html").read_text(encoding="utf-8")
        assert '<form class="search-box" action="../search.html" role="search">' in page
        assert '<input type="search" name="q"' in page
        # Only the article is indexed, so a result never points at the navigation.
        assert page.count("<article data-pagefind-body>") == 1


def test_every_page_links_the_privacy_policy(site):
    for page in site.rglob("*.html"):
        up = "../" * len(page.relative_to(site).parent.parts)
        assert f'<a href="{up}privacy.html">Privacy</a>' in page.read_text("utf-8"), page
    home = (site / "index.html").read_text(encoding="utf-8")
    assert 'The <a href="privacy.html">privacy policy</a>' in home


def test_the_site_says_how_to_check_a_download(site):
    home = (site / "index.html").read_text(encoding="utf-8")
    guide = (site / "guide/overview.html").read_text(encoding="utf-8")
    assert '<a href="guide/overview.html#check-a-download">' in home
    for page in (home, guide):
        assert "SHA256SUMS" in page and "Get-FileHash" in page
        assert "sha256sum --check" in page


def test_the_privacy_policy_names_what_a_bug_report_fills_in(site):
    """The policy lists each line the desktop puts in the form, so a new one must be
    added to it; a feature request gets none."""
    from urllib.parse import parse_qs, urlsplit

    from breadsched.versioning import issue_details, issue_url

    text = " ".join((ROOT / "PRIVACY.md").read_text(encoding="utf-8").split())
    said = {
        "BreadSched": "the BreadSched version",
        "Interface": "the interface",
        "Platform": "the operating system and its version",
        "Python": "the Python version",
        "Installed from": "how BreadSched was installed",
    }
    lines = issue_details().splitlines()
    assert [line.split(":")[0].split(" 2")[0] for line in lines] == list(said)
    assert all(words in text for words in said.values())
    assert set(parse_qs(urlsplit(issue_url("bug")).query)) == {"template", "details"}
    assert set(parse_qs(urlsplit(issue_url("feature")).query)) == {"template"}


def test_the_application_opens_these_pages_for_its_guide_parts(site):
    from breadsched.user_guide import GUIDE_PARTS, ONLINE_GUIDE, online_url

    assert ONLINE_GUIDE == "https://hdholm.github.io/BreadSched/guide/"
    for part in GUIDE_PARTS:
        page = online_url(part.id).removeprefix("https://hdholm.github.io/BreadSched/")
        assert (site / page).is_file(), part.id
    assert online_url("desktop", "find-your-way-around").endswith(
        "guide/desktop.html#find-your-way-around"
    )
    built = (site / "guide/desktop.html").read_text(encoding="utf-8")
    assert 'id="find-your-way-around"' in built


@pytest.mark.skipif(
    importlib.util.find_spec("pagefind") is None,
    reason="the pagefind package is not installed; the Website workflow installs it",
)
def test_pagefind_indexes_every_article(tmp_path):
    import json

    output = tmp_path / "_site"
    module = _builder()
    module.build(output)
    module.index_search(output)
    entry = json.loads((output / "pagefind/pagefind-entry.json").read_text(encoding="utf-8"))
    pages = [p for p in output.rglob("*.html") if "data-pagefind-body" in p.read_text("utf-8")]
    # The guide's five pages, money basics, and the code signing and privacy policies.
    assert len(pages) == 8
    assert sum(language["page_count"] for language in entry["languages"].values()) == len(pages)
    assert (output / "pagefind/pagefind-ui.js").is_file()


def test_the_guide_links_its_parts_to_one_another_and_other_files_to_github(site):
    overview = (site / "guide/overview.html").read_text(encoding="utf-8")
    assert 'href="../guide/desktop.html#reports-and-breadlets"' in overview
    desktop = (site / "guide/desktop.html").read_text(encoding="utf-8")
    assert 'href="../guide/overview.html#' in desktop and "USER_GUIDE.md" not in desktop
    changelog = (site / "guide/changelog.html").read_text(encoding="utf-8")
    assert 'href="https://github.com/hdholm/BreadSched/blob/main/DESIGN.md"' in changelog


def test_the_five_stages_each_have_a_picture(site):
    index = (site / "index.html").read_text(encoding="utf-8")
    assert index.count('<li><div class="stage">') == 5
    for name in re.findall(r'src="images/([a-z]+\.png)"', index):
        assert (site / "images" / name).is_file(), name


class TestMarkdown:
    def _render(self, text: str, target: str = "guide/overview.html") -> str:
        module = _builder()
        return module.Renderer(ROOT / "src/breadsched/USER_GUIDE.md", target).render(text)

    def test_headings_take_githubs_anchors_and_repeat_with_a_number(self):
        out = self._render("## Plan and projection\n\n## Notes\n\n## Notes\n")
        assert '<h2 id="plan-and-projection">' in out
        assert '<h2 id="notes">' in out and '<h2 id="notes-1">' in out

    def test_lists_nest_and_items_continue(self):
        out = self._render("- one\n  still one\n  - inner\n- two\n\n1. first\n2. second\n")
        assert out.count("<ul>") == 2 and "<li>one still one" in out
        assert "<ol>" in out and "<li>second</li>" in out

    def test_tables_code_and_inline_marks(self):
        out = self._render(
            "| A | B |\n| --- | --- |\n| `x` | **y** |\n\n```bash\na < b\n```\n\n*e* and _f_\n"
        )
        assert "<th>A</th>" in out and "<td><code>x</code></td>" in out
        assert "<td><strong>y</strong></td>" in out
        assert '<pre><code class="language-bash">a &lt; b</code></pre>' in out
        assert "<em>e</em> and <em>f</em>" in out

    def test_links_to_other_repository_files_go_to_github(self):
        out = self._render("[d](../../DESIGN.md#product-boundary) [w](guide/web.md#print)")
        assert (
            'href="https://github.com/hdholm/BreadSched/blob/main/DESIGN.md#product-boundary"'
            in out
        )
        assert 'href="../guide/web.html#print"' in out
