"""The licensing checks: the two Open Game License copies, the README's identification, and the discovery surfaces.

The root `LICENSE-OGL.md` ships in the wheel's `.dist-info/licenses/`, and `src/osrlib/data/LICENSE-OGL.md`
ships beside the data. Both must state the same Open Game Content identification and the same complete
Section 15 notice. The discovery surfaces say what osrlib is, so they must not use Necrotic Gnome's
Product Identity.
"""

import ast
import re
import subprocess
import tomllib
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent
ROOT_LICENSE = REPO / "LICENSE-OGL.md"
PACKAGED_LICENSE = REPO / "src" / "osrlib" / "data" / "LICENSE-OGL.md"

# The heading on a line of its own. The preamble also quotes the heading in a sentence, and that mention is not
# the start of the license text.
_BODY_START = re.compile(r"^DESIGNATION OF PRODUCT IDENTITY$", re.MULTILINE)
_BODY_END = "END OF LICENSE"
_SRD_LAST_ENTRY = "Old-School Essentials System Reference Document © 2019 Gavin Norman. Author Gavin Norman."
_OSRLIB_ENTRY = "osrlib System Reference Document data compilation © 2026 Marsh Macy."
_IDENTIFICATION_START = "As section 8 of the Open Game License requires"
_IDENTIFICATION_END = "\n\n## License text"

# The SRD's former host now serves a rules reference that isn't Open Game Content. Only the archived copy may be
# linked, and the live address appears only in the preamble sentence that says so and in the upstream license text.
_LIVE_HOST = "oldschoolessentials." + "necroticgnome.com"
_ARCHIVED_ADDRESS = re.compile(r"https://web\.archive\.org/web/\d+/https://" + re.escape(_LIVE_HOST) + r"\S*")
_LIVE_ADDRESS_SENTENCE = f"The SRD's former address, `https://{_LIVE_HOST}/srd/`, now serves a 2026 rules reference."
_PRODUCT_IDENTITY_SENTENCE = f"All text on the main page (<https://{_LIVE_HOST}/srd>) is product identity."

# Product Identity that the SRD designates, plus the keyword form and abbreviation of the name.
_PRODUCT_IDENTITY = re.compile(r"old-school essentials|old-school-essentials|necrotic gnome|\bOSE\b", re.IGNORECASE)


def _body_start(text: str) -> int:
    heading = _BODY_START.search(text)
    assert heading is not None, "the license file has no DESIGNATION OF PRODUCT IDENTITY heading line"
    return heading.start()


def _body(text: str) -> str:
    start = _body_start(text)
    end = text.index(_BODY_END, start) + len(_BODY_END)
    return text[start:end]


def _identification(text: str) -> str:
    start = text.index(_IDENTIFICATION_START)
    return text[start : text.index(_IDENTIFICATION_END, start)]


def _site_description() -> str:
    lines = (REPO / "mkdocs.yml").read_text(encoding="utf-8").splitlines()
    start = next(index for index, line in enumerate(lines) if line.startswith("site_description:"))
    value = [lines[start].removeprefix("site_description:").strip().removeprefix(">-").strip()]
    for line in lines[start + 1 :]:
        if line and not line.startswith(" "):
            break
        value.append(line.strip())
    return " ".join(part for part in value if part)


class TestLicenseCopies:
    def test_the_body_starts_at_the_heading_line_not_at_the_preambles_mention(self):
        text = ROOT_LICENSE.read_text(encoding="utf-8")
        assert '"DESIGNATION OF PRODUCT IDENTITY"' in text[: _body_start(text)], "the preamble no longer quotes it"
        assert _body(text).startswith("DESIGNATION OF PRODUCT IDENTITY\n")

    def test_the_root_and_packaged_copies_are_identical(self):
        root = ROOT_LICENSE.read_text(encoding="utf-8")
        packaged = PACKAGED_LICENSE.read_text(encoding="utf-8")
        assert _body(root) == _body(packaged), "the license bodies differ"
        assert root == packaged, "the preambles differ"

    @pytest.mark.parametrize("path", [ROOT_LICENSE, PACKAGED_LICENSE], ids=["root", "packaged"])
    def test_the_osrlib_entry_follows_the_last_srd_entry(self, path):
        body = _body(path.read_text(encoding="utf-8"))
        assert f"{_SRD_LAST_ENTRY}\n\n{_OSRLIB_ENTRY}\n\n{_BODY_END}" in body

    def test_the_preamble_links_the_archived_license_page_not_the_live_site(self):
        text = ROOT_LICENSE.read_text(encoding="utf-8")
        preamble = text[: _body_start(text)]
        assert "https://web.archive.org/web/20260611045813/" in preamble
        assert "](https://oldschoolessentials.necroticgnome.com" not in preamble

    def test_the_readme_repeats_the_identification(self):
        identification = _identification(ROOT_LICENSE.read_text(encoding="utf-8"))
        readme = (REPO / "README.md").read_text(encoding="utf-8")
        licensing = readme.split("## Licensing", 1)[1]
        assert identification in licensing, "the README's identification differs from the license file's"


class TestLiveSrdAddress:
    def test_the_live_address_appears_only_where_the_license_file_allows(self):
        if not (REPO / ".git").exists():
            pytest.skip("this check reads the tracked files of a git checkout")
        tracked = subprocess.run(
            ["git", "ls-files", "-z"], cwd=REPO, capture_output=True, text=True, check=True
        ).stdout.split("\0")
        allowed = {
            path.relative_to(REPO).as_posix(): (_LIVE_ADDRESS_SENTENCE, _PRODUCT_IDENTITY_SENTENCE)
            for path in (ROOT_LICENSE, PACKAGED_LICENSE)
        }
        found = []
        for name in tracked:
            if not name or name.startswith("srd/") or name == "tests/test_licensing.py":
                continue
            try:
                text = (REPO / name).read_text(encoding="utf-8")
            except UnicodeDecodeError, FileNotFoundError, IsADirectoryError:
                continue
            for line in text.splitlines():
                if _LIVE_HOST not in _ARCHIVED_ADDRESS.sub("", line):
                    continue
                if any(sentence in line for sentence in allowed.get(name, ())):
                    continue
                found.append(f"{name}: {line[:120]}")
        assert found == [], "link the archived license page instead of the live SRD address"


class TestDiscoverySurfaces:
    def test_the_package_description_names_no_product_identity(self):
        description = tomllib.loads((REPO / "pyproject.toml").read_text(encoding="utf-8"))["project"]["description"]
        assert not _PRODUCT_IDENTITY.search(description), description

    def test_the_keywords_name_no_product_identity(self):
        keywords = tomllib.loads((REPO / "pyproject.toml").read_text(encoding="utf-8"))["project"]["keywords"]
        assert keywords
        assert not [keyword for keyword in keywords if _PRODUCT_IDENTITY.search(keyword)]

    def test_the_site_description_names_no_product_identity(self):
        description = _site_description()
        assert description.startswith("B/X"), description
        assert not _PRODUCT_IDENTITY.search(description), description

    def test_the_package_summary_line_names_no_product_identity(self):
        docstring = ast.get_docstring(ast.parse((REPO / "src" / "osrlib" / "__init__.py").read_text(encoding="utf-8")))
        summary = docstring.splitlines()[0]
        assert not _PRODUCT_IDENTITY.search(summary), summary
