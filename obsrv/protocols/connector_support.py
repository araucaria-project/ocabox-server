"""What the device connectors share in reporting a failed request: the burst log of failures and the error of a
wrong argument."""
import logging
import traceback

from obcom.data_colection.coded_error import TreeOtherError
from serverish.base.burst_log import BurstLog

#: A request failing over and over is logged once in full, then summed up once per window (the repeats go to
#: DEBUG): a dead endpoint polled every few seconds must not flood the journal.
LOG_BURST_WINDOW = 600.0  # s


class FailureLog:
    """Failed requests of a connector, logged as one burst per request (:class:`BurstLog`): a request failing on
    every poll writes one line in full, then one summary per :data:`LOG_BURST_WINDOW`."""

    def __init__(self, logger: logging.Logger, window: float = LOG_BURST_WINDOW):
        self._burst_log = BurstLog(logger, window=window)

    def failure(self, request: str, message: str) -> None:
        """``request`` names what failed (the same text on every poll), ``message`` says how."""
        self._burst_log.warning(f"Failures of {request}", message)

    def unexpected(self, request: str, error: BaseException) -> None:
        """An exception no mapping knows: a fault of TIC, logged with its traceback."""
        trace = ''.join(traceback.format_exception(error)).rstrip()
        self._burst_log.warning(f"Failures of {request}", f"Unexpected error in {request}: {trace}")


def wrong_argument(message: str) -> TreeOtherError:
    """A parameter of the request the device cannot take (4007): the client has to change the request."""
    return TreeOtherError(code=4007, message=message, severity=TreeOtherError.SEVERITY_NORMAL)
