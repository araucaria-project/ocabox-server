"""The IRIS tree of the tests: ``TreeIrisObservatory`` built from the observatory configuration below instead of
the configuration files of the machine, so the tests run the same on every checkout and in CI.

The layout follows ``tree.iris`` of ocabox-config-ocm (mount, covers, focuser on Pilar; dome on ALPACA; camera and
filter wheel on iriscom), with the options the IRIS connectors need. Addresses are placeholders: each test points the
components it uses at its fake device.
"""
import copy

from obsrv.tree_components.specialized_components.tree_iris import TreeIrisObservatory
from test.protocols.iris_ccd.fake_iriscom import camera_options, filterwheel_options

_PILAR = '127.0.0.1:1'
_IRISCOM = '127.0.0.1:2'

IRIS_OBSERVATORY = {
    'comment': 'IRIS of the tests',
    'lon': -70.20136,
    'lat': -24.59858,
    'elev': 2817,
    'epoch': 2000,
    'components': {
        'mount': {
            'kind': 'telescope', 'protocol': 'pilar', 'address': _PILAR, 'device_number': 0, 'type': 'az',
            'components': {
                'derotator': {'kind': 'rotator', 'protocol': 'pilar', 'device_number': 2},
            },
        },
        'covercalibrator': {'kind': 'covercalibrator', 'protocol': 'pilar', 'address': _PILAR, 'device_number': 0},
        'dome': {'kind': 'dome', 'protocol': 'alpaca', 'address': 'http://127.0.0.1:3/api/v1', 'device_number': 0},
        'camera': {'kind': 'camera', 'device_number': 0, 'dir': 'iris', **camera_options(_IRISCOM)},
        'filterwheel': {'kind': 'filterwheel', 'device_number': 0, **filterwheel_options(_IRISCOM)},
        'focuser': {'kind': 'focuser', 'protocol': 'pilar', 'address': _PILAR, 'device_number': 0},
    },
}


class IrisTestTree(TreeIrisObservatory):
    """``TreeIrisObservatory`` with :data:`IRIS_OBSERVATORY` in place of ``tree.iris`` of the configuration files."""

    def _connect_to_observatory(self):
        options = copy.deepcopy(IRIS_OBSERVATORY)
        self._observatory.observatory_configuration_rare = copy.deepcopy(options)
        self._observatory._setup(options)
