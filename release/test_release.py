"""The release build fails on what must not be published, and passes when clean.

They build the package, so they need the build backend from the network the
first time.
"""

from __future__ import annotations

import base64
import io
import re
import shutil
import sys
import tarfile
import zipfile
from pathlib import Path
from typing import Any

import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec, ed25519, rsa

sys.path.insert(0, str(Path(__file__).resolve().parent))

from build import ROOT, build
from scan import deny_list, scan

EXPECTED_WHEEL = {
    "bindable/__init__.py", "bindable/__main__.py", "bindable/_version.py", "bindable/api.py",
    "bindable/background.py", "bindable/banner.py", "bindable/bindable-terminal-logo.json",
    "bindable/cli.py", "bindable/commands.py", "bindable/config.py",
    "bindable/errors.py", "bindable/handoff.py",
    "bindable/keys.py", "bindable/menu.py", "bindable/output.py", "bindable/py.typed",
    "bindable/store.py",
}


def _copy(tmp_path: Path) -> Path:
    tree = tmp_path / "tree"
    ignored = shutil.ignore_patterns(".git", ".venv", "dist", "__pycache__", ".*_cache",
                                     "*.egg-info")
    shutil.copytree(ROOT, tree, ignore=ignored)
    return tree


def _sdist(tmp_path: Path, name: str, data: bytes) -> Path:
    path = tmp_path / "x.tar.gz"
    with tarfile.open(path, "w:gz") as archive:
        info = tarfile.TarInfo(name)
        info.size = len(data)
        archive.addfile(info, io.BytesIO(data))
    return path


def test_the_clean_build_passes_and_holds_the_tool_only(tmp_path: Path) -> None:
    out = tmp_path / "out"
    assert build(_copy(tmp_path), out) == 0
    wheel = next(out.glob("*.whl"))
    with zipfile.ZipFile(wheel) as archive:
        names = {n for n in archive.namelist() if ".dist-info/" not in n}
        metadata = next(archive.read(n).decode() for n in archive.namelist()
                        if n.endswith("/METADATA"))
    assert names == EXPECTED_WHEEL
    assert "Project-URL: Homepage, https://bindable-ai.com\n" in metadata
    assert "Project-URL: Source, https://github.com/bindable-ai/cli\n" in metadata
    # The README is the page on PyPI, where a link to a file beside it is broken.
    assert re.findall(r"\]\((?!https://)[^)]*\)", metadata) == []
    with tarfile.open(next(out.glob("*.tar.gz"))) as archive:
        top = {m.name.split("/")[1] for m in archive.getmembers() if m.name.count("/")}
    # The build backend adds .gitignore by itself.
    assert top == {"bindable", "README.md", "LICENSE", "NOTICE", "pyproject.toml",
                   "PKG-INFO", ".gitignore"}


@pytest.mark.parametrize("planted", [
    "-----BEGIN PRIVATE KEY-----",
    "see https://" + "staging.bindable" + "-ai.com",
    "fixed in XYZ" + "-123",
])
def test_a_planted_build_fails_and_writes_nothing(planted: str, tmp_path: Path) -> None:
    tree = _copy(tmp_path)
    with (tree / "bindable" / "cli.py").open("a", encoding="utf-8") as file:
        file.write(f"# {planted}\n")
    out = tmp_path / "out"
    assert build(tree, out) == 1
    assert not out.exists()


def test_a_deny_list_kept_elsewhere_adds_words(tmp_path: Path) -> None:
    words = tmp_path / "deny.txt"
    words.write_text("# one per line\nzebra\n", encoding="utf-8")
    extra = deny_list(str(words))
    assert scan(_sdist(tmp_path, "a.py", b"a zebra"), extra)
    assert scan(_sdist(tmp_path, "a.py", b"a horse"), extra) == []


@pytest.mark.parametrize("encoding", ["DER", "PEM"])
@pytest.mark.parametrize("form", ["PKCS8", "TraditionalOpenSSL"])
@pytest.mark.parametrize("kind", ["ec", "rsa", "ed25519"])
def test_a_real_private_key_is_a_hit_with_or_without_its_header(
    kind: str, form: str, encoding: str, tmp_path: Path
) -> None:
    if (kind, form) == ("ed25519", "TraditionalOpenSSL"):
        pytest.skip("there is no such form")
    key: Any = {
        "ec": lambda: ec.generate_private_key(ec.SECP256R1()),
        "rsa": lambda: rsa.generate_private_key(65537, 2048),
        "ed25519": ed25519.Ed25519PrivateKey.generate,
    }[kind]()
    raw = key.private_bytes(
        getattr(serialization.Encoding, encoding),
        getattr(serialization.PrivateFormat, form),
        serialization.NoEncryption(),
    )
    text = raw if encoding == "PEM" else b'K = "' + base64.b64encode(raw) + b'"'
    assert any("private key" in hit for hit in scan(_sdist(tmp_path, "a.py", text)))


def test_a_token_and_what_cannot_be_read_are_hits(tmp_path: Path) -> None:
    assert scan(_sdist(tmp_path, "a.py", b"bnd_ag_" + b"a1" * 16))
    assert scan(_sdist(tmp_path, "key.der", b"\x30\x81\x87\x02\x01\x00"))


def test_only_the_licence_itself_is_exempt(tmp_path: Path) -> None:
    licence = (ROOT / "LICENSE").read_bytes()
    assert scan(_sdist(tmp_path, "LICENSE", licence)) == []
    planted = b"\nhttps://" + b"staging.bindable" + b"-ai.com"
    assert scan(_sdist(tmp_path, "LICENSE", licence + planted))
