"""Regression: instrument connectors must NOT silently swallow transient
TCP errors. ECONNREFUSED, broken pipe, and timeouts against the device
must surface as ``TreeOtherError(4005, NORMAL)`` so cycle-query
subscribers running ``ErrorPolicy.SERVICE`` (PMS-style daemons)
auto-recover when the device returns. Device-replied errors (an
``E<code>`` reply of iriscom, ``FAILED`` / ``DENIED`` / ``COMMAND ERROR``
of Pilar, a numeric ALPACA error) must surface as
``TreeOtherError(4009, NORMAL)`` ("device reported an error") rather than
being swallowed.

See ``doc/errors.md`` "TEMPORARY vs NORMAL — blip vs sustained" for the
convention and issue #20 for the failure mode this test guards against.
"""
from __future__ import annotations

import asyncio
import unittest
from unittest.mock import AsyncMock, MagicMock

from obcom.data_colection.coded_error import TreeOtherError, TreeStructureError
from obcom.data_colection.response_error import ResponseError
from obsrv.protocols.alpaca.alpaca_connector import AlpacaConnector
from obsrv.protocols.alpaca.alpaca_exceptions import AlpacaError
from obsrv.protocols.iris_ccd.iris_ccd_connector import IrisCcdConnector, IrisReply
from obsrv.protocols.pilar.pilar_connector import PilarConnector, PilarDeviceError, PilarUnavailable
from obsrv.protocols.pilar.pilar_tpl2 import Tpl2Busy, Tpl2CommandError, Tpl2LinkError, Tpl2Timeout
from test.protocols.iris_ccd.fake_iriscom import fast_settings as iris_fast_settings
from test.protocols.pilar.helpers import component as pilar_component, fast_settings as pilar_fast_settings


def _make_iris_connector(command: AsyncMock) -> IrisCcdConnector:
    """An IrisCcdConnector whose iriscom session answers through ``command`` (no sockets)."""
    c = IrisCcdConnector(settings=iris_fast_settings())
    session = MagicMock()
    session.busy_with = None
    session.command = command
    c._session = MagicMock(return_value=session)
    return c


def _make_iris_component(kind: str = 'camera', address: str = '127.0.0.1:8888') -> MagicMock:
    component = MagicMock()
    component.kind = kind
    component.sys_id = f'iris.{kind}'
    component.get_option_recursive.return_value = address
    return component


class IrisCcdTransientErrorsTest(unittest.IsolatedAsyncioTestCase):
    async def asyncTearDown(self):
        IrisCcdConnector.close_all()

    async def test_get_connection_refused_raises_4005_normal(self):
        connector = _make_iris_connector(AsyncMock(side_effect=ConnectionRefusedError(111, 'Connection refused')))
        with self.assertRaises(TreeOtherError) as ctx:
            await connector.get(_make_iris_component(), 'connected')
        self.assertEqual(ctx.exception.code, 4005)
        self.assertEqual(ctx.exception.severity, ResponseError.SEVERITY_NORMAL)

    async def test_get_timeout_raises_4005_normal(self):
        connector = _make_iris_connector(AsyncMock(side_effect=asyncio.TimeoutError()))
        with self.assertRaises(TreeOtherError) as ctx:
            await connector.get(_make_iris_component(), 'connected')
        self.assertEqual(ctx.exception.code, 4005)
        self.assertEqual(ctx.exception.severity, ResponseError.SEVERITY_NORMAL)

    async def test_get_broken_pipe_raises_4005_normal(self):
        connector = _make_iris_connector(AsyncMock(side_effect=BrokenPipeError()))
        with self.assertRaises(TreeOtherError) as ctx:
            await connector.get(_make_iris_component(), 'xfer')
        self.assertEqual(ctx.exception.code, 4005)
        self.assertEqual(ctx.exception.severity, ResponseError.SEVERITY_NORMAL)

    async def test_device_error_reply_raises_4009_normal(self):
        """iriscom answered ``E<code>``: the connector worked, the instrument faulted — 4009 NORMAL with the
        iriscom code in ``device_errno``, distinct from a TIC-internal value-build failure."""
        connector = _make_iris_connector(AsyncMock(
            return_value=IrisReply(command='clear', ok=False, code=300, message='Reset failed.')))
        with self.assertRaises(TreeOtherError) as ctx:
            await connector.put(_make_iris_component(), 'clear')
        self.assertEqual(ctx.exception.code, 4009)
        self.assertEqual(ctx.exception.severity, ResponseError.SEVERITY_NORMAL)
        self.assertEqual(ctx.exception.kwargs.get('device_errno'), 300)

    async def test_put_connection_refused_raises_4005_normal(self):
        connector = _make_iris_connector(AsyncMock(side_effect=ConnectionRefusedError(111, 'Connection refused')))
        with self.assertRaises(TreeOtherError) as ctx:
            await connector.put(_make_iris_component(), 'xfer', Host='aux')
        self.assertEqual(ctx.exception.code, 4005)
        self.assertEqual(ctx.exception.severity, ResponseError.SEVERITY_NORMAL)

    async def test_put_device_error_raises_4009_normal(self):
        connector = _make_iris_connector(AsyncMock(
            return_value=IrisReply(command='sync', ok=False, code=300, message='Camera electronics not responding.')))
        with self.assertRaises(TreeOtherError) as ctx:
            await connector.put(_make_iris_component(), 'connected', Connected=True)
        self.assertEqual(ctx.exception.code, 4009)
        self.assertEqual(ctx.exception.severity, ResponseError.SEVERITY_NORMAL)


class AlpacaDeviceErrorTest(unittest.TestCase):
    """ALPACA numeric driver faults (e.g. ASCOM InvalidOperationException 1035
    "Telescope is not ready, please clear Error") surface as
    ``TreeOtherError(4009, NORMAL)`` carrying the driver's ``error_number`` in
    ``device_errno`` — distinct from device-busy (4008) and from a TIC-internal
    value-build failure (2002). ``raise_tree_exeption`` re-raises the mapped
    coded error and logs the failure once per request."""

    @staticmethod
    def _connector() -> AlpacaConnector:
        return AlpacaConnector()  # no request is sent: the HTTP session is created lazily on the first one

    def test_not_implemented_errnos_raise_3002_critical(self):
        """ASCOM NotImplemented (0x400, a CommandBool the driver lacks) and ActionNotImplemented (0x40C, an
        unknown vendor Action) are the driver's permanent answer: 3002 CRITICAL, so polling clients stop."""
        for errno, verb in ((0x400, 'DomeFansRunning'), (0x40C, 'fansstatus')):
            with self.subTest(errno=errno), self.assertRaises(TreeStructureError) as ctx:
                self._connector().raise_tree_exeption(
                    AlpacaError(errno, "Not Implemented"), address="http://tcu:11116/api/v1/dome/0/x", verb=verb)
            self.assertEqual(ctx.exception.code, 3002)
            self.assertEqual(ctx.exception.severity, ResponseError.SEVERITY_CRITICAL)
            self.assertEqual(ctx.exception.kwargs.get('device_errno'), errno)
            self.assertIn(verb, ctx.exception.message)

    def test_not_implemented_logged_once_per_verb(self):
        """One WARNING per request (URL and verb) for the life of the connector; another verb on the same
        URL (all Actions share /action) is reported on its own."""
        connector, url = self._connector(), "http://tcu:11116/api/v1/focuser/0/action"
        with self.assertLogs('alpaca_connector', level='DEBUG') as logs:
            for verb in ('fansstatus', 'fansstatus', 'fansstatus', 'otheraction'):
                with self.assertRaises(TreeStructureError):
                    connector.raise_tree_exeption(AlpacaError(0x40C, "Not Implemented"), address=url, verb=verb)
        warnings = [r.getMessage() for r in logs.records if r.levelname == 'WARNING']
        self.assertEqual(len(warnings), 2)
        self.assertIn(f"{url} fansstatus", warnings[0])
        self.assertIn(f"{url} otheraction", warnings[1])

    def test_repeated_failure_logged_once_per_window(self):
        """A request failing on every poll: the first failure is a WARNING, the repeats within the burst
        window are DEBUG (BurstLog sums them up when the window closes)."""
        connector, url = self._connector(), "http://tcu:11111/api/v1/dome/0/azimuth"
        with self.assertLogs('alpaca_connector', level='DEBUG') as logs:
            for _ in range(5):
                with self.assertRaises(TreeOtherError):
                    connector.raise_tree_exeption(AlpacaError(1035, "Dome is not ready"), address=url)
        levels = [r.levelname for r in logs.records]
        self.assertEqual(levels, ['WARNING'] + ['DEBUG'] * 4)

    def test_numeric_error_raises_4009_with_device_errno(self):
        err = AlpacaError(1035, "Telescope is not ready, please clear Error")
        with self.assertRaises(TreeOtherError) as ctx:
            self._connector().raise_tree_exeption(
                err, address="http://tcu:11111/api/v1/telescope/0/slewtocoordinatesasync")
        self.assertEqual(ctx.exception.code, 4009)
        self.assertEqual(ctx.exception.severity, ResponseError.SEVERITY_NORMAL)
        self.assertEqual(ctx.exception.kwargs.get('device_errno'), 1035)
        self.assertIn("clear Error", ctx.exception.message)

    def test_device_busy_errno_still_raises_4008(self):
        err = AlpacaError(20072, "DRV_ACQUIRING")
        with self.assertRaises(TreeOtherError) as ctx:
            self._connector().raise_tree_exeption(err, address="http://tcu:11111/x")
        self.assertEqual(ctx.exception.code, 4008)


def _make_pilar_connector(read: AsyncMock) -> PilarConnector:
    """A PilarConnector whose link reads through ``read`` (no sockets, no watcher)."""
    c = PilarConnector(settings=pilar_fast_settings())
    link = MagicMock()
    link.read = read
    c._link = MagicMock(return_value=link)
    return c


class PilarTransientErrorsTest(unittest.IsolatedAsyncioTestCase):
    """Pilar: a refused or lost link is sustained (4005 NORMAL, like IRIS-CCD); a single missed reply or a pool
    momentarily without a free connection is a blip the next poll absorbs (4005 TEMPORARY); a refusal by Pilar is
    the device's answer (4009 NORMAL)."""

    async def _get(self, error: BaseException) -> TreeOtherError:
        connector = _make_pilar_connector(AsyncMock(side_effect=error))
        with self.assertRaises(TreeOtherError) as ctx:
            await connector.get(pilar_component('telescope', '127.0.0.1:65432'), 'azimuth')
        return ctx.exception

    async def test_connection_refused_raises_4005_normal(self):
        e = await self._get(Tpl2LinkError('cannot connect to 127.0.0.1:65432: Connection refused'))
        self.assertEqual((e.code, e.severity), (4005, ResponseError.SEVERITY_NORMAL))

    async def test_outage_raises_4005_normal(self):
        e = await self._get(PilarUnavailable('Pilar at 127.0.0.1:65432 has not answered for over 180 s'))
        self.assertEqual((e.code, e.severity), (4005, ResponseError.SEVERITY_NORMAL))

    async def test_missed_reply_raises_4005_temporary(self):
        e = await self._get(Tpl2Timeout('no reply from Pilar'))
        self.assertEqual((e.code, e.severity), (4005, ResponseError.SEVERITY_TEMPORARY))

    async def test_no_free_connection_is_transport_not_device_busy(self):
        """An exhausted pool says nothing about the device: 4005 TEMPORARY, never 4008 ("device busy")."""
        e = await self._get(Tpl2Busy('Pilar 127.0.0.1:65432: no free connection in 5 s'))
        self.assertEqual((e.code, e.severity), (4005, ResponseError.SEVERITY_TEMPORARY))

    async def test_device_refusals_raise_4009_normal(self):
        for error in (PilarDeviceError('Pilar: POSITION.HORIZONTAL.AZ FAILED'),
                      Tpl2CommandError('GET POSITION.HORIZONTAL.AZ', 'DENIED')):
            with self.subTest(error=type(error).__name__):
                e = await self._get(error)
                self.assertEqual((e.code, e.severity), (4009, ResponseError.SEVERITY_NORMAL))
