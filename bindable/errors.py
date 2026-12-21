"""What can stop a command, and the exit code each one gives.

Every command ends in exactly one of these exit codes, with or without
``--json``, so an agent driving the tool can branch on the number alone:

====  ==================  ====================================================
code  name                meaning
====  ==================  ====================================================
0     OK                  done
1     REFUSED             Bindable refused, or a record did not verify
2     USAGE               the command or its input is wrong
3     WAITING             a person still has to act in the browser; run again
4     UNREACHABLE         Bindable could not be reached
5     NOT_SIGNED_IN       no session on this machine: run ``bindable login``
6     NOT_CONFIRMED       a step needs a yes that was not given
====  ==================  ====================================================
"""

from __future__ import annotations

from typing import Any

OK = 0
REFUSED = 1
USAGE = 2
WAITING = 3
UNREACHABLE = 4
NOT_SIGNED_IN = 5
NOT_CONFIRMED = 6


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

    def __init__(self, message: str = "Not signed in on this machine. Run: bindable login") -> None:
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
