"""The package is the command line tool and nothing more: it asks Bindable
to verify, and holds no code that checks a record itself."""

from __future__ import annotations

import ast
from pathlib import Path

PACKAGE = Path(__file__).resolve().parents[1] / "bindable"

#: Modules that would let the package check a record itself.
NOT_IMPORTED = {"hashlib", "hmac", "cryptography.hazmat.primitives.hashes",
                "cryptography.hazmat.primitives.asymmetric.utils"}


def _imports(path: Path) -> set[str]:
    found: set[str] = set()
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Import):
            found |= {alias.name for alias in node.names}
        elif isinstance(node, ast.ImportFrom) and node.module:
            found.add(node.module)
            found |= {f"{node.module}.{alias.name}" for alias in node.names}
    return found


def test_no_module_imports_record_checking_code() -> None:
    for path in sorted(PACKAGE.glob("*.py")):
        assert not (_imports(path) & NOT_IMPORTED), path.name


def test_only_the_key_pair_module_uses_cryptography() -> None:
    users = {p.name for p in PACKAGE.glob("*.py")
             if any(m.startswith("cryptography") for m in _imports(p))}
    assert users == {"keys.py"}


def test_the_key_pair_module_never_signs() -> None:
    text = (PACKAGE / "keys.py").read_text(encoding="utf-8")
    assert ".sign(" not in text and ".verify(" not in text


def test_the_package_has_no_subpackages() -> None:
    assert [p for p in PACKAGE.iterdir() if p.is_dir() and p.name != "__pycache__"] == []


def test_python_3_11_keeps_importlib_metadata_below_10_2() -> None:
    text = (Path(__file__).parents[1] / "pyproject.toml").read_text(encoding="utf-8")
    assert """'importlib-metadata<10.2; python_version == "3.11"',""" in text
    assert 'requires-python = ">=3.10"' in text
