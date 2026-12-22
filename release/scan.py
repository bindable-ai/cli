"""Scan a built wheel or source archive for what must not be published.

    python release/scan.py [--deny FILE] dist/*

Prints every hit as ``archive:file:line: what: text`` and exits 1 if there is
one. Every file is read, whatever its name, and so are the file names. A file
that cannot be read as text, or an archive inside the archive, is itself a hit:
nothing goes out unread.

Checked always: private keys and Bindable tokens, and the wording check of
``wording.py`` (denied words, ticket and work order shapes, host names other
than the public API and the hosted MCP Gate).

``--deny FILE`` adds words of your own, one regular expression per line, kept
outside this repository. ``BINDABLE_RELEASE_DENY`` names the same file.

The release folder is not published.
"""

from __future__ import annotations

import hashlib
import os
import re
import sys
import tarfile
import zipfile
from collections.abc import Iterator
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import wording

PRIVATE_KEY = re.compile(
    r"BEGIN (?:[A-Z]+ )*PRIVATE KEY"
    r"|\bMHcCAQEEI|\bMIG[HT]AgEAM|\bMC4CAQAwBQYDK2Vw"  # DER in base64: EC, PKCS8, Ed25519
    r"|\bMII[A-Za-z0-9+/]{3}IBA(?:AKC|DANB)"  # RSA
    r"""|["']private_(?:scalar|key_pem|key)["']\s*:\s*["'][^"']"""
    r"""|["']d["']\s*:\s*["'][A-Za-z0-9_-]{42,}["']"""  # a JWK's private part
    r"|\bbnd_(?:sk|gt|ag)_[A-Za-z0-9]{24,}"
)

CHECKS = {"private key": PRIVATE_KEY}

#: The Apache License 2.0 as shipped. Its text is exempt from the wording check.
LICENSE_SHA256 = "c71d239df91726fc519c6eb72d318ec65820627232b2f796219e87dcf35d0ab4"


def deny_list(path: str | None) -> dict[str, re.Pattern[str]]:
    """Words of your own, from a file outside the repository."""
    path = path or os.environ.get("BINDABLE_RELEASE_DENY")
    if not path:
        return {}
    words = {}
    for line in Path(path).read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line and not line.startswith("#"):
            words[f"denied word {len(words) + 1}"] = re.compile(line, re.IGNORECASE)
    return words


def files(archive: Path) -> Iterator[tuple[str, bytes]]:
    """Every file in a wheel or a ``.tar.gz``."""
    if archive.suffix == ".whl":
        with zipfile.ZipFile(archive) as wheel:
            for name in wheel.namelist():
                if not name.endswith("/"):
                    yield name, wheel.read(name)
        return
    with tarfile.open(archive, "r:gz") as source:
        for member in source.getmembers():
            if member.isdir():
                continue
            opened = source.extractfile(member) if member.isfile() else None
            # A link has no bytes of its own: NUL makes it unreadable, so a hit.
            yield member.name, opened.read() if opened else b"\0"


def scan(archive: Path, extra: dict[str, re.Pattern[str]] | None = None) -> list[str]:
    """Each hit in one archive; empty when it is clean."""
    checks = {**CHECKS, **(extra or {})}
    hits = []
    for name, data in files(archive):
        where = f"{archive.name}:{name}"
        hits += [f"{where}: {what} in the file name"
                 for what, p in checks.items() if p.search(name)]
        try:
            text = data.decode("utf-8")
        except UnicodeDecodeError:
            text = "\0"
        if "\0" in text:
            hits.append(f"{where}: not readable as text")
            continue
        is_license = hashlib.sha256(data).hexdigest() == LICENSE_SHA256
        for what, pattern in checks.items():
            if is_license and what not in CHECKS:
                continue
            for found in pattern.finditer(text):
                line = text.count("\n", 0, found.start()) + 1
                shown = "" if what == "private key" else f": {' '.join(found[0].split())}"
                hits.append(f"{where}:{line}: {what}{shown}")
        if not is_license:
            for line, what, shown in wording.hits(text):
                hits.append(f"{where}:{line}: {what}" + (f": {shown}" if shown else ""))
    return hits


def main(arguments: list[str]) -> int:
    deny = None
    if arguments[:1] == ["--deny"] and len(arguments) > 1:
        deny, arguments = arguments[1], arguments[2:]
    archives = [Path(a) for a in arguments]
    if not archives:
        print(__doc__, file=sys.stderr)
        return 2
    extra = deny_list(deny)
    hits = []
    for archive in archives:
        found = scan(archive, extra)
        hits += found
        state = f"{len(found)} hits" if found else "clean"
        print(f"{archive.name}: {sum(1 for _ in files(archive))} files, {state}")
    print("\n".join(hits), end="\n" if hits else "")
    return 1 if hits else 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
