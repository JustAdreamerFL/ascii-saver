#!/usr/bin/env python3
"""Update release version metadata consistently across the repository."""
from __future__ import annotations

import argparse
import datetime as dt
import re
from pathlib import Path

MAINTAINER = "JustAdreamerFL <Slavouli@gmail.com>"
DAYS = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")
MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun",
          "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")


def debian_date(date: dt.date) -> str:
    return f"{DAYS[date.weekday()]}, {date.day:02d} {MONTHS[date.month - 1]} {date.year} 00:00:00 +0000"


def rpm_date(date: dt.date) -> str:
    return f"{DAYS[date.weekday()]} {MONTHS[date.month - 1]} {date.day:02d} {date.year}"


def validate(version: str) -> str:
    value = version.removeprefix("v")
    if not re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+", value):
        raise ValueError(f"Invalid version: {version}")
    return value


def replace_once(path: Path, pattern: str, replacement: str, *, count: int = 1) -> None:
    text = path.read_text(encoding="utf-8")
    updated, changes = re.subn(pattern, replacement, text, count=count, flags=re.MULTILINE)
    if changes != count:
        raise ValueError(f"Could not update {path}")
    path.write_text(updated, encoding="utf-8")


def bump(root: Path, version: str, date: dt.date) -> list[Path]:
    version = validate(version)
    changed: list[Path] = []

    version_file = root / "VERSION"
    version_file.write_text(f"{version}\n", encoding="utf-8")
    changed.append(version_file)

    build_info = root / "src/build_info.py"
    replace_once(build_info, r'^BUILD_VERSION = "[^"]+"$', f'BUILD_VERSION = "{version}"')
    changed.append(build_info)

    changelog = root / "debian/changelog"
    text = changelog.read_text(encoding="utf-8")
    if f"({version})" not in text:
        entry = (
            f"ascii-saver ({version}) unstable; urgency=medium\n\n"
            f"  * Release {version}.\n\n"
            f" -- {MAINTAINER}  {debian_date(date)}\n\n"
        )
        changelog.write_text(entry + text, encoding="utf-8")
    changed.append(changelog)

    spec = root / "packaging/fedora/ascii-saver.spec"
    text = spec.read_text(encoding="utf-8")
    text = re.sub(r"^Version:\s+\S+$", f"Version:        {version}", text, count=1, flags=re.MULTILINE)
    if f"- {version}-1" not in text.split("%changelog", 1)[-1]:
        entry = (
            f"* {rpm_date(date)} {MAINTAINER} - {version}-1\n"
            f"- Release {version}.\n\n"
        )
        text = text.replace("%changelog\n", "%changelog\n" + entry, 1)
    spec.write_text(text, encoding="utf-8")
    changed.append(spec)

    pkgbuild = root / "packaging/arch/PKGBUILD"
    replace_once(pkgbuild, r"^pkgver=.*$", f"pkgver={version}")
    changed.append(pkgbuild)

    metainfo = root / "data/com.github.justadreamerfl.asciisaver.metainfo.xml"
    text = metainfo.read_text(encoding="utf-8")
    if f'version="{version}"' not in text:
        text, changes = re.subn(
            r"^(\s*)<releases>\s*$",
            lambda match: (
                f"{match.group(1)}<releases>\n"
                f'{match.group(1)}  <release version="{version}" date="{date.isoformat()}"/>'
            ),
            text,
            count=1,
            flags=re.MULTILINE,
        )
        if not changes:
            raise ValueError(f"Could not find <releases> in {metainfo}")
        metainfo.write_text(text, encoding="utf-8")
    changed.append(metainfo)

    return changed


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("version")
    parser.add_argument("--root", type=Path, default=Path(__file__).resolve().parent.parent)
    parser.add_argument("--date", type=dt.date.fromisoformat, default=dt.date.today())
    args = parser.parse_args()
    try:
        changed = bump(args.root, args.version, args.date)
    except ValueError as error:
        parser.error(str(error))
    for path in changed:
        print(path.relative_to(args.root))
    print("Update README and the release note manually.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
