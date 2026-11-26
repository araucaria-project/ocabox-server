"""Handlers of the filter wheel: filters and focus offsets from the configuration of the component, the position
(kept by TIC, iriscom reports nothing), moves and rehome. A move is a long operation of the session."""
import logging
from typing import Any, Dict, Tuple

from obcom.data_colection.address import AddressError
from obcom.data_colection.coded_error import TreeStructureError

from obsrv.protocols.iris_ccd.iris_ccd_exceptions import IrisConfigError
from obsrv.protocols.iris_ccd.iris_ccd_session import IrisSession
from obsrv.protocols.iris_ccd.handlers.base import HandlerBase

logger = logging.getLogger('iris_ccd_connector')     # one logger for the whole IRIS CCD connector


class FilterWheelHandlers(HandlerBase):
    """Mixin of :class:`IrisCcdConnector`: handlers of the ``filterwheel`` component."""

    def _filter_table(self, component) -> Dict[str, Tuple[int, Any]]:
        """``filters`` of the component as ``{name: (slot, focus_offset)}``, ``focus_offset`` not checked here
        (``None`` when not given). Two formats of ``filters`` are accepted:

        * a mapping of filter names to iriscom slots: ``{J: 8, H: 7, K: 5}``;
        * a list of filters, the format of the observatory configuration:
          ``[{name: J, position: 8, focus_offset: 0, description: ..., style: ..., modifier: ...}, ...]``;
          ``name`` and ``position`` (the iriscom slot) are required, ``focus_offset`` is optional, the other keys
          are not used by the connector.
        """
        filters = self._option(component, 'filters')
        if isinstance(filters, dict) and filters:
            entries = [(name, slot, None) for name, slot in filters.items()]
        elif isinstance(filters, (list, tuple)) and filters:
            entries = []
            for i, item in enumerate(filters):
                if not isinstance(item, dict) or 'name' not in item or 'position' not in item:
                    raise IrisConfigError(f"{component.sys_id}: filters[{i}] must have 'name' and 'position', "
                                          f"got {item!r}")
                entries.append((item['name'], item['position'], item.get('focus_offset')))
        else:
            raise IrisConfigError(f"{component.sys_id}: 'filters' must map filter names to slot numbers "
                                  f"or list filters with 'name' and 'position'")
        out = {}
        for name, slot, offset in entries:
            if name is None or str(name) == '':
                raise IrisConfigError(f"{component.sys_id}: a filter without a name (slot {slot!r})")
            if isinstance(slot, bool) or not isinstance(slot, int) or \
                    not self.settings.first_slot <= slot <= self.settings.last_slot:
                raise IrisConfigError(f"{component.sys_id}: filter {name!r} has slot {slot!r}, expected an integer "
                                      f"{self.settings.first_slot}..{self.settings.last_slot}")
            if str(name) in out:
                raise IrisConfigError(f"{component.sys_id}: filter {name!r} is configured more than once")
            out[str(name)] = (slot, offset)
        return out

    def _filters(self, component) -> Dict[str, int]:
        return {name: slot for name, (slot, _) in self._filter_table(component).items()}

    async def _get_names(self, component, data) -> Dict[str, int]:
        return self._filters(component)

    async def _get_focusoffsets(self, component, data) -> list:
        """Focus offsets indexed like ``position``, i.e. by the iriscom slot number. A slot gets ``focus_offset``
        of its filter (list format of ``filters``), replaced by the entry of the filter in ``focus_offsets`` of the
        component when there is one; other slots get ``default_focus_offset`` of the protocol settings."""
        table = self._filter_table(component)
        configured = component.get_option_recursive('focus_offsets') or {}
        if not isinstance(configured, dict):
            raise IrisConfigError(f"{component.sys_id}: 'focus_offsets' must map filter names to offsets")
        offsets = [self.settings.default_focus_offset] * (self.settings.last_slot + 1)
        for name, (slot, offset) in table.items():
            if offset is None:
                continue
            if isinstance(offset, bool) or not isinstance(offset, int):
                raise IrisConfigError(f"{component.sys_id}: focus_offset of filter {name!r} must be an integer, "
                                      f"got {offset!r}")
            offsets[slot] = offset
        for name, offset in configured.items():
            if str(name) not in table:
                raise IrisConfigError(f"{component.sys_id}: focus offset for {name!r}, which is not in 'filters'")
            if isinstance(offset, bool) or not isinstance(offset, int):
                raise IrisConfigError(f"{component.sys_id}: focus offset of {name!r} must be an integer, "
                                      f"got {offset!r}")
            offsets[table[str(name)][0]] = offset
        return offsets

    async def _get_position(self, component, data) -> int:
        position = self._session(component).filter_position
        return self.settings.unknown_position if position is None else position

    def _slot(self, component, value) -> Tuple[int, str]:
        filters = self._filters(component)
        if isinstance(value, str) and value in filters:
            return filters[value], value
        slot = self._as_int(value, 'Position')
        for name, s in filters.items():
            if s == slot:
                return slot, name
        raise AddressError(code=1003, message=f"Slot {slot} has no filter in the configuration; available: "
                                              f"{', '.join(f'{n}={s}' for n, s in filters.items())}")

    async def _put_position(self, component, data) -> dict:
        slot, name = self._slot(component, self._param(data, 'Position'))
        session = self._session(component)
        if self.settings.skip_same_position and session.filter_position == slot:
            logger.info(f"IRIS CCD ({session.address}): filter {name} ({slot}) already in place, not moved")
            return {'position': slot, 'name': name, 'moved': False}
        return await session.operation('filter move', lambda: self._move_filter(session, slot, name))

    async def _move_filter(self, session: IrisSession, slot: int, name: str) -> dict:
        s = self.settings
        session.filter_position = None
        logger.info(f"IRIS CCD ({session.address}): moving filter wheel to {name} ({slot})")
        reply = await session.exchange(f"{s.commands['filter']} {slot}", s.timeouts['filter_move'])
        reply.require_ok()
        session.filter_position = slot
        logger.info(f"IRIS CCD ({session.address}): filter wheel at {name} ({slot})")
        return {'position': slot, 'name': name, 'moved': True}

    async def _put_rehome(self, component, data) -> dict:
        if not self.settings.rehome_enabled:
            raise TreeStructureError(code=3002, severity=TreeStructureError.SEVERITY_CRITICAL,
                                     message="Filter wheel rehome is disabled (filterwheel.rehome_enabled in "
                                             "iris_ccd_config.yml)")
        session = self._session(component)
        return await session.operation('filter rehome', lambda: self._rehome(session))

    async def _rehome(self, session: IrisSession) -> dict:
        s = self.settings
        session.filter_position = None
        logger.info(f"IRIS CCD ({session.address}): filter wheel rehome started")
        reply = await session.exchange(f"{s.commands['filter']} {s.commands['filter_rehome']}",
                                       s.timeouts['filter_rehome'])
        reply.require_ok()
        logger.info(f"IRIS CCD ({session.address}): filter wheel rehome done, no filter selected")
        return {'position': s.unknown_position, 'name': None, 'moved': True}
