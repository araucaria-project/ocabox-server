"""Errors of the IRIS CCD connector; ``IrisCcdConnector._serve`` translates them to Ocabox codes."""
from typing import Optional


class IrisTimeout(TimeoutError):
    """iriscom did not answer in time."""


class IrisUnreachable(ConnectionError):
    """iriscom did not answer lately (a timeout, a refusal): requests fail at once until the cooldown ends, or it
    has not answered since a long operation timed out."""


class IrisProtocolError(Exception):
    """A reply of iriscom which cannot be understood."""


class IrisDeviceError(Exception):
    """iriscom answered ``E<code>``, or answered OKAY with something else than the command must produce."""

    def __init__(self, code: Optional[int], message: str):
        super().__init__(message)
        self.code = code
        self.message = message


class IrisBusy(Exception):
    """iriscom is busy with a long operation started by TIC."""

    def __init__(self, operation: str):
        super().__init__(operation)
        self.operation = operation


class IrisConfigError(Exception):
    """The configuration of the protocol or of a component is missing or wrong."""


class IrisRequestError(Exception):
    """A request iriscom cannot take, e.g. a command longer than its packet (4007)."""


class IrisTelemetryUnavailable(Exception):
    """No recent enough value of a NATS subject the connector reads (the detector temperature) (4005)."""
