"""What can stop a command, and the exit code each one gives.

Every command ends in exactly one of these exit codes, with or without
``--json``, so an agent driving the tool can branch on the number alone:

====  ==============  ========================================================
code  meaning
====  ==============  ========================================================
0     ok              done
1     error           Bindable refused, a record did not verify, the command
                      or its input is wrong, or Bindable could not be reached
3     action needed   a person still has to act (in the browser, or say yes);
                      the message names what to do, then run the same command
5     not signed in   no session on this machine: run ``bindable auth login``
====  ==============  ========================================================

Every message that stops a command names the next command to run.
"""

from __future__ import annotations

from typing import Any

OK = 0
ERROR = 1
ACTION_NEEDED = 3
NOT_SIGNED_IN = 5

# The kinds of stop, each with its exit code.
REFUSED = ERROR
USAGE = ERROR
UNREACHABLE = ERROR
WAITING = ACTION_NEEDED
NOT_CONFIRMED = ACTION_NEEDED


class Stop(Exception):
    """A command cannot go on. Carries what the person or the agent needs."""

    exit_code = REFUSED
    code = "refused"

    def __init__(self, message: str, *, code: str | None = None, **details: Any) -> None:
        super().__init__(message)
        self.message = message
        if code is not None:
            self.code = code
        self.details = {k: v for k, v in details.items() if v is not None}
        #: More for a person to read, under the message. Not in ``--json``.
        self.lines: list[str] = []


class Refused(Stop):
    """Bindable answered with a refusal."""

    def __init__(
        self, message: str, *, code: str, status: int, request_id: str | None = None,
        retry_after: float | None = None,
    ) -> None:
        super().__init__(message, code=code, status=status, request_id=request_id,
                         retry_after=retry_after)
        self.status = status
        self.request_id = request_id
        self.retry_after = retry_after


class Usage(Stop):
    exit_code = USAGE
    code = "usage"


class Unreachable(Stop):
    exit_code = UNREACHABLE
    code = "unreachable"


class NotSignedIn(Stop):
    exit_code = NOT_SIGNED_IN
    code = "not_signed_in"

    def __init__(
        self, message: str = "Not signed in on this machine. Run: bindable auth login"
    ) -> None:
        super().__init__(message)


class NotConfirmed(Stop):
    exit_code = NOT_CONFIRMED
    code = "not_confirmed"


class Waiting(Stop):
    """A person has to act in the browser before the command can finish.

    Raised with ``--no-wait``, or when the wait runs out. Running the same
    command again picks up where it stopped.
    """

    exit_code = WAITING
    code = "waiting"

    def __init__(self, message: str, *, step: str, status: str, url: str | None = None,
                 **details: Any) -> None:
        super().__init__(message, step=step, status=status, url=url, **details)
        self.step = step
        self.status = status
        self.url = url
