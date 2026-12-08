"""Regression: instrument connectors must NOT silently swallow transient
TCP errors. ECONNREFUSED, broken pipe, and timeouts against the device
must surface as ``TreeOtherError(4005, NORMAL)`` so cycle-query
subscribers running ``ErrorPolicy.SERVICE`` (PMS-style daemons)
auto-recover when the device returns. Device-replied errors (raised as
``RuntimeError`` inside the connector) must surface as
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
from obsrv.protocols.iris_ccd.iris_ccd_connector import IrisCcdConnector
from obsrv.protocols.pilar.pilar_connector import PilarConnector


def _make_iris_connector() -> IrisCcdConnector:
    """Build an IrisCcdConnector skipping cfg load — only the fields we
    exercise in the get/put/call paths need to be set."""
    c = IrisCcdConnector.__new__(IrisCcdConnector)
    c._command_map = {
        'camera': {
            'camerastate': {'command': 'STATUS'},
            'binx': {'command': 'BINX'},
        },
    }
    c._actions_map = {
        'startexposure': [{'command': 'EXPOSE', 'value': '{duration}'}],
    }
    return c


def _make_iris_component(kind: str = 'camera', address: str = '127.0.0.1:8888') -> MagicMock:
    component = MagicMock()
    component.kind = kind
    component.sys_id = f'iris.{kind}'
    component.get_option_recursive.return_value = address
    return component


class IrisCcdTransientErrorsTest(unittest.IsolatedAsyncioTestCase):
    async def test_get_connection_refused_raises_4005_normal(self):
        connector = _make_iris_connector()
        connector._execute_command = AsyncMock(
            side_effect=ConnectionRefusedError(111, 'Connection refused')
        )
        with self.assertRaises(TreeOtherError) as ctx:
            await connector.get(_make_iris_component(), 'camerastate')
        self.assertEqual(ctx.exception.code, 4005)
        self.assertEqual(ctx.exception.severity, ResponseError.SEVERITY_NORMAL)

    async def test_get_timeout_raises_4005_normal(self):
        connector = _make_iris_connector()
        connector._execute_command = AsyncMock(side_effect=asyncio.TimeoutError())
        with self.assertRaises(TreeOtherError) as ctx:
            await connector.get(_make_iris_component(), 'camerastate')
        self.assertEqual(ctx.exception.code, 4005)
        self.assertEqual(ctx.exception.severity, ResponseError.SEVERITY_NORMAL)

    async def test_get_broken_pipe_raises_4005_normal(self):
        connector = _make_iris_connector()
        connector._execute_command = AsyncMock(side_effect=BrokenPipeError())
        with self.assertRaises(TreeOtherError) as ctx:
            await connector.get(_make_iris_component(), 'camerastate')
        self.assertEqual(ctx.exception.code, 4005)
        self.assertEqual(ctx.exception.severity, ResponseError.SEVERITY_NORMAL)

    async def test_get_runtime_error_raises_4009_normal(self):
        """Device-replied error (RuntimeError raised inside _execute_command
        when the device returns non-OKAY) surfaces as 4009 NORMAL ("device
        reported an error") — the connector worked, the instrument faulted;
        distinct from a TIC-internal value-build failure, retryable per the
        client ErrorPolicy."""
        connector = _make_iris_connector()
        connector._execute_command = AsyncMock(
            side_effect=RuntimeError('IRIS CCD error: PARAM_OUT_OF_RANGE')
        )
        with self.assertRaises(TreeOtherError) as ctx:
            await connector.get(_make_iris_component(), 'camerastate')
        self.assertEqual(ctx.exception.code, 4009)
        self.assertEqual(ctx.exception.severity, ResponseError.SEVERITY_NORMAL)

    async def test_put_connection_refused_raises_4005_normal(self):
        connector = _make_iris_connector()
        connector._execute_command = AsyncMock(
            side_effect=ConnectionRefusedError(111, 'Connection refused')
        )
        with self.assertRaises(TreeOtherError) as ctx:
            await connector.put(_make_iris_component(), 'binx', value=2)
        self.assertEqual(ctx.exception.code, 4005)
        self.assertEqual(ctx.exception.severity, ResponseError.SEVERITY_NORMAL)

    async def test_put_runtime_error_raises_4009_normal(self):
        connector = _make_iris_connector()
        connector._execute_command = AsyncMock(
            side_effect=RuntimeError('IRIS CCD error: BUSY')
        )
        with self.assertRaises(TreeOtherError) as ctx:
            await connector.put(_make_iris_component(), 'binx', value=2)
        self.assertEqual(ctx.exception.code, 4009)
        self.assertEqual(ctx.exception.severity, ResponseError.SEVERITY_NORMAL)

    async def test_call_connection_refused_raises_4005_normal(self):
        connector = _make_iris_connector()
        connector._execute_command = AsyncMock(
            side_effect=ConnectionRefusedError(111, 'Connection refused')
        )
        with self.assertRaises(TreeOtherError) as ctx:
            await connector.call(_make_iris_component(), 'startexposure', duration=1.0)
        self.assertEqual(ctx.exception.code, 4005)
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


def _make_pilar_connector() -> PilarConnector:
    c = PilarConnector.__new__(PilarConnector)
    c._command_map = {'mount': {'rightascension': 'POSITION.MOUNT.RA'}}
    c._actions_map = {}
    c._timeouts = {'get': 1.0, 'set': 1.0}
    c._focuser_multiplier = 1
    return c


class PilarTransientErrorsTest(unittest.IsolatedAsyncioTestCase):
    """Pilar surfaces the same ``_TEMPORARY_IO_ERRORS`` family — verify
    severity matches iris (NORMAL, not TEMPORARY) so the convention is
    consistent across instrument connectors."""

    async def test_get_connection_refused_raises_4005_normal(self):
        connector = _make_pilar_connector()
        connector._get_connection_resources = AsyncMock(
            side_effect=ConnectionError('Pilar at 127.0.0.1:65432 not reachable')
        )
        connector._is_outage = MagicMock(return_value=True)  # suppress the warning log
        component = MagicMock()
        component.kind = 'mount'
        component.sys_id = 'pilar.mount'
        component.get_option_recursive.return_value = '127.0.0.1:65432'

        with self.assertRaises(TreeOtherError) as ctx:
            await connector.get(component, 'rightascension')
        self.assertEqual(ctx.exception.code, 4005)
        self.assertEqual(ctx.exception.severity, ResponseError.SEVERITY_NORMAL)

    async def test_get_timeout_raises_4005_normal(self):
        connector = _make_pilar_connector()
        connector._get_connection_resources = AsyncMock(side_effect=asyncio.TimeoutError())
        connector._is_outage = MagicMock(return_value=True)
        component = MagicMock()
        component.kind = 'mount'
        component.sys_id = 'pilar.mount'
        component.get_option_recursive.return_value = '127.0.0.1:65432'

        with self.assertRaises(TreeOtherError) as ctx:
            await connector.get(component, 'rightascension')
        self.assertEqual(ctx.exception.code, 4005)
        self.assertEqual(ctx.exception.severity, ResponseError.SEVERITY_NORMAL)
