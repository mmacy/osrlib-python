"""Generate the licensing page: the MIT and OGL split, the trademark disclaimer, and the OGL text.

Runs under mkdocs-gen-files at build time. The page reproduces the license file that ships
inside the data package, so the site and the wheel state the same Open Game Content
identification and the same complete Section 15 copyright notice. The page's preamble adds
the MIT license link and the trademark disclaimer, and leaves the identification to the file.
"""

from pathlib import Path

import mkdocs_gen_files

import osrlib

_PREAMBLE = """\
# Licensing

osrlib contains library code licensed under the [MIT license](https://github.com/mmacy/osrlib-python/blob/main/LICENSE)
and Open Game Content used under the Open Game License 1.0a. The license file below, which ships in the package as
`osrlib/data/LICENSE-OGL.md`, identifies which portions of osrlib are Open Game Content and reproduces the license
with its complete Section 15 copyright notice.

osrlib is an independent project and is not affiliated with or endorsed by Necrotic Gnome. "Old-School Essentials"
is a trademark of Necrotic Gnome, used here only to identify the source document. osrlib makes no claim of
compatibility.

"""

_license_path = Path(osrlib.__file__).parent / "data" / "LICENSE-OGL.md"
_license_text = _license_path.read_text(encoding="utf-8")

# Demote the license file's headings so they nest under this page's title.
_demoted = "\n".join(f"#{line}" if line.startswith("#") else line for line in _license_text.splitlines())

with mkdocs_gen_files.open("licensing.md", "w") as page:
    page.write(_PREAMBLE)
    page.write(_demoted + "\n")
