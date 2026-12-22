"""``bindable``, the Bindable command line tool.

Tag, track, and control your agents across domains and ecosystems.

Sign in, create an agent, connect the hosted MCP Gate to your AI client,
and verify a Receipt. Run ``bindable --help``.
"""

import sys

if sys.version_info < (3, 10):  # noqa: UP036 - the message for an older Python
    sys.exit(
        "bindable needs Python 3.10 or newer; this is Python "
        + ".".join(str(part) for part in sys.version_info[:3])
        + ". Install a newer Python, then run: pipx install bindable"
    )

from ._version import __version__

__all__ = ["__version__"]
