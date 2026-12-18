# Changelog
All notable changes to this project will be documented in this file.

## [Unreleased]

## [2.14.0]
### Added
- IRIS-CCD connector rewritten (ZukPiotr): one `IrisSession` per iriscom address shared by the camera and the
  filter wheel, replies matched to their command, long operations (exposure, filter move) shielded so they run to
  the end when the client stops waiting, the detector temperature read from NATS. New component options:
  `exposuremin`, `exposuremax`, `cameraxsize`, `cameraysize`, `sensorname`, `ccdtemperature: {subject, value_path,
  max_age}` (camera) and `filters` (filter wheel); without them the requests that need them answer `3001`.
- Pilar connector rewritten (ZukPiotr): a TPL2 client with a pool of connections (a reserved seat for stopping the
  mount, extra ones for long moves, a breaker after a failed connect), `PilarLink` with a watcher whose snapshot
  answers reads, and Pilar's periodic freezes handled (commands done after the freeze, tracking resumed).
  Procedures for the mount, covers, focuser and derotator.
- IRIS-CCD: iriscom that does not answer makes the session fail at once (`4005 NORMAL`) for
  `timeouts.unreachable_cooldown`, then it is asked again; queued requests no longer wait 5 s each.
- IRIS-CCD: after a long operation timed out the session stays busy (`4008`) until iriscom answers `sync`, so no
  command waits in iriscom's socket to run later; past `timeouts.unsettled_limit` the answer is `4005 NORMAL`.
- Pilar: static limits (ZD, focuser) are read as soon as Pilar answers; idle connections are closed when an outage
  begins; TCP keepalive on TPL2 connections.
### Changed
- IRIS-CCD and Pilar log failed requests as bursts (one line in full, then one summary per 600 s), like ALPACA;
  the burst log is shared (`obsrv/protocols/connector_support.py`).
- IRIS-CCD and Pilar: a wrong argument is `4007` (was `1003`, which is request bookkeeping); an unexpected exception
  is `2002 NORMAL` logged with its traceback (was taken for a wrong argument, or reached the tree untranslated).
- Pilar: no free connection in the pool is `4005 TEMPORARY` (was `4008` "device busy"); `COMMAND ERROR` is `4009`
  (was `2002`); a plain SET asked during a freeze waits for its end and answers with its outcome (was done in the
  background after answering success).
- Pilar: a read during a freeze, or in `post_freeze_guard` after it, is `4005 TEMPORARY`: there is no current
  value, and an older one is not passed off as current (the connector of #74 served values up to
  `freeze_snapshot_max_age` = 30 s old stamped as current; the setting is removed). The cache masks the gap within
  the client's T2; a client that wants to ride through IRIS freezes (16-18 s) declares a T2 above that. `slewing`
  stays answered from TIC's own knowledge while a move it commanded has not ended.
- Pilar: a slew is refused (`4009`) when Pilar answers but does not give its ZD limit (was sent with the altitude
  unchecked).
- IRIS-CCD: `filterwheel.unknown_position` is `-1` again and may not be a slot number (`0` read as slot 0).
- `TreeIrisObservatory` is the ALPACA tree adapter with its own configuration section
  (`data_collection.TreeIrisObservatory`) and closes the IRIS-CCD sessions and Pilar links on stop.
### Fixed
- IRIS-CCD telemetry reader: only `ServerishError` is a NATS failure (`4005`); other exceptions are not hidden.
- Pilar: cancelling a background operation no longer swallows the cancellation of its caller.
### Removed
- The unused direct `nats-py` dependency.

## [2.13.0]
### Changed
- ALPACA: a driver's `NotImplemented` (0x400, e.g. a `CommandBool` it lacks) and `ActionNotImplemented` (0x40C, an
  unknown vendor `Action`) answer `3002 CRITICAL` (with `device_errno`) instead of `4009 NORMAL`: they are the
  driver's permanent answer, so polling clients stop instead of retrying forever (wg25: TOI's mirror and dome fan
  subscriptions, an ERROR and a WARNING every 12 s). Logged as one WARNING per request (URL and `Action` /
  `Command`, which share one URL per device) for the life of the server.
- ALPACA: every failed request is logged once, in `raise_tree_exeption` (before: an ERROR in the response check
  and a WARNING in the mapping, for each failure), and as a burst per request (serverish `BurstLog`, 600 s window):
  a request failing on every poll writes one line in full, then one summary per window; the repeats go to DEBUG.
- Requires serverish >= 2.3.2 (`BurstLog`).

## [2.12.0]
### Added
- NATS service driver: silence is verified, not assumed. A service TIC does not hear (no heartbeat and no status
  for 3 keepalives) is asked directly over core NATS (`rpc.<realm>.<scope>.self.alive`; any answer counts, a
  refusal too), with pauses growing from 1 s to 60 s, for as long as the silence lasts. The 4005 error of a GET
  says what was found: the service is not running, does not answer, cannot be asked - or it answers, so it is
  alive and its status does not reach TIC. The last case is a fault of TIC's NATS readers and is logged as ERROR;
  TIC reports it and repairs nothing. Error codes are unchanged, only the message is longer.
- NATS service driver: the end of a status or heartbeat reader is logged as ERROR and named in the error of
  a GET. After the status reader stopped the driver answers no GET, also while the heartbeat still arrives:
  what TIC holds is the state from before, not the current one. (The cache above the driver keeps serving
  a value for as long as its age fits the tolerance of the request, as for any source which went silent.)

## [2.11.1]
### Fixed
- Publishing the observatory configuration to NATS no longer lets a publish failure escape: the handler imported
  `TimeoutError` from nats-py, which shadowed the builtin, so a missing JetStream ack
  (`MessengerPublishAckTimeout`, serverish >= 2.2.0) and every other transport error went uncaught. It now catches
  `ServerishError` and reports the failure as before (log + `False`).
- NATS service driver: a request that fails because the NATS connection is missing or closed is a
  `TreeOtherError(4005)` naming the subject, instead of an unhandled serverish exception.
### Changed
- Requires serverish >= 2.3.0 (error contract: every messenger failure is a `ServerishError`); no direct nats-py
  imports are left in the server.

## [2.11.0]
### Added
- `driver` in the component configuration: `kind` says what a component is, `driver` how TIC talks to it (the
  vendor mechanism). TIC chooses the class by the pair; without a driver, the standard class of the kind (or an
  inert optical element). Only TIC reads `driver`; everything above it sees generic kinds. Drivers today:
  `tertiary` / `covercalibrator` / `flatscreen` + `asa-autoslew` (AutoSlew actions on the mount), `mirrorcell` +
  `asa-acc` (actions on the ACC focuser). An unknown driver skips that component with an ERROR.
- Drivers live apart from the generic tree: `obsrv/telescope_devices/drivers/`, one module per driver
  (`asa_autoslew.py`, `asa_acc.py`), each class registering itself with `@driver(kind, name)`
  (`driver_registry.py`). `device_tree.py` keeps only the generic kinds and their contracts.
- Flat screen lamp: `FlatScreen` contract and `FlatScreenAutoslew` (`kind: flatscreen, driver: asa-autoslew`,
  option `lamp_level`, default 5). PUT `lampon` / `lampoff`; GET `commanded` = the last command TIC sent,
  `{lamp: on|off|null, at: ISO UTC|null}` (null since TIC started). GET `lamp` is 3002: AutoSlew cannot read the
  mount's fan output the lamp hangs on. A command is not a reading.
### Changed
- `telescope.domeflatlampon` / `domeflatlampoff` are deprecated and switch through the flat screen device, so it
  remembers the command whoever sends it; without one (a `flatscreen` with a `driver`) they are 3002 — the mount
  no longer carries the AutoSlew lamp action itself.
- Vendor classes renamed `<Kind><Driver>` and moved to `obsrv.telescope_devices.drivers`: `TertiaryOCA` →
  `asa_autoslew.TertiaryAutoslew`, `CoverCalibratorOCA` → `asa_autoslew.CoverCalibratorAutoslew`,
  `MirrorCellACC` → `asa_acc.MirrorCellACC`.
- The ALPACA device scan probes its own list of ASCOM device types (`ASCOM_DEVICE_TYPES`) instead of the tree's
  kinds, so it no longer probes tertiary or mirror cell as ALPACA devices.
### Fixed
- A `TreeStructureError` with an explicit code (3002: the device does not implement the method, e.g. the tertiary
  and mirror cell contracts, the unreadable flat screen lamp) reached the client as a bare 3001 without its
  message: `get_response` took every `TreeStructureError` for the routing signal. Only the bare one (3000, "not
  mine") routes on to the subcontractor now; a coded one is the answer.
- `Observatory.add_component` forwards `driver`.
- Flat screen switching is serialised, so `commanded` follows the order of the commands, not of their replies.
### Deprecated
- Vendor kinds `tertiaryOCA`, `mirrorcellACC`, `covercalibratorOCA`: they still build, with a warning naming the
  `kind` + `driver` to configure instead.

## [2.10.1]
### Changed
- Requires serverish >= 2.2.1, checked by the import guard: with 2.0.x `TreeNatsService` subscribes to the service's status but never receives it, so every GET is 4005 (found running the TIC ↔ NATS ↔ optics chain).
### Removed
- `AlpacaConnector.create_http_session_sync` — deprecated, unused, and unusable with current aiohttp (a session must be created inside a running loop; `get_http_session` does it lazily).
### Fixed
- Tests: stale imports (`ReservationError`, `obsrv.data_collection.alpaca_api`) and the special-permission test now pin the 2.1.0 contract (the flag alone bypasses the reservation).

## [2.10.0]
### Added
- `TreeNatsService`: the generic NATS protocol driver. A TIC subtree `<scope>.<realm>` is served by a NATS service under the subject grammar of oca_nats_config#2 — GETs from `status.<realm>.<scope>.<element>.<item>` (subscribed, pushed into the cache, served from memory while the service is alive; silent for 3 × keepalive ⇒ 4005), PUTs as RPC on `rpc.<realm>.<scope>.<element>.<item>` with the caller and the remaining deadline forwarded and the blocker's gate parameters stripped. Liveness by broker clock from status messages and `svc.heartbeat.<service_type>.<variant>`. Service refusals keep their obcom code; no responder ⇒ 4005, no answer in time ⇒ 4002, reply outside the contract ⇒ 2002. Place it under the telescope's blocker.
### Changed
- New dependency `datamodels` (>= 0.5.0, `datamodels.messages`), checked by the import guard.
- Requires astropy >= 7: the family runs on numpy 2.x only, and astropy 6 breaks on numpy >= 2.4 (`np.in1d` removed).

## [2.9.0]
### Added
- Optical-path components without a device in TIC (`sky`, `flatscreen`, `lamp`, `fiber`, `splitter`, `mirror`, `spectrograph`, … — the kinds of `obcom.optics`) become inert `OpticalElement` nodes: their configuration (`optics:`, `positions:`, `paths:`, `light:`) is published with the rest, they never reach a connector, and every request gets 3002 CRITICAL. A TIC device class for a kind takes precedence (D-F1, #52).
- `TreeCache.push_value(address, value)`: a provider that learns values without being asked stores them in the cache, and waiting cycle-query subscribers get a change within the same loop tick. Providers declare `VALUE_PUSHING` and are wired with `set_value_sink(cache.push_value)`.
### Changed
- A component that cannot be built from the configuration (unknown or missing `kind`, constructor error) is skipped with an ERROR naming it; its siblings and the published `observatory` block survive. Before, one such component emptied the whole telescope with a WARNING.
- `assert_push_wiring` checks `VALUE_PUSHING` providers too and walks broker default providers.
- Requires ocabox-common >= 1.6.0 (import guard).

## [2.8.1]
### Changed
- `ocabox-common` dependency follows git master again (no tag pin); the import guard keeps the 1.4.0 minimum.

## [2.8.0]
### Changed
- Severity audit: 3003 subcontractor catch-all, 4001 solver sub-task failures and 4002 are NORMAL; the 2003 counter/T2 verdict severity is capped at NORMAL. CRITICAL stays with configuration-fixed causes (1002, 3001, 3002, 4003, 4006).
- doc/errors.md: rule for choosing CRITICAL; 3003 registered.

## [2.7.2]
### Changed
- ocabox-common pinned to the 1.4.0 release (git tag/rev) and checked at import time.

## [2.7.1]
### Changed
- Freezer: the default T2 for a declaring request without `time_of_data_max_age`
  comes from the shared `ValueRequest.default_max_age` rule (2*T1 floored at
  5 s; requires ocabox-common >= 1.4.0). Explicit T2 unchanged

## [2.7.0]
### Changed
- Retired `wait_for_psce` helper: all call sites migrated to `asyncio.timeout`
  (py ≥ 3.11); `obsrv/utils/asyncio_util_functions.py` deleted; Python floor
  bumped to `^3.11` (#48)

## [2.6.2]
### Fixed
- `wait_for_psce`: abandoned inner `wait_for` task's exception is now always
  retrieved (done-callback at creation) — no more `Task exception was never
  retrieved` journal noise vs dead Alpaca hosts (#46)

## [2.6.1]
### Fixed
- Freezer: reply margin (`alarm_timeout`) adapts to the client's request
  window — `min(configured, max(0.1, 0.2*window))`; windows shorter than the
  fixed margin no longer 4004-livelock (tight-T2 clients get served) (#44)

## [2.6.0]
### Added
- **Staleness Contract, phase 2**: freezer honors `value_policy` +
  `time_of_data_max_age` (T2, default `2*tolerance`) — healthy cadence stays
  on T1, failures masked and retried inside the (T1, T2] repair window, rich
  `Value(None, tags={reason, last_good, last_good_ts})` past T2 once per
  episode, counter retired for declared requests; TreeCache treats recovery
  after a failure episode as a value change. Undeclared requests unchanged.
  (ocabox-common#8, #40, resolves #28)

## [2.5.2]
### Added
- `value_policy` reserved in the cyclic-query strip-list (Staleness Contract
  phase 0, #39) — future clients cannot leak it to ASCOM drivers.

## [2.5.1]
### Fixed
- **astropy 8 compatibility**: `tree_ephemeris` used `get_moon` (removed in astropy 7);
  replaced with `get_body("moon", ...)`, compatible with astropy 5–8.

## [2.5.0]
### Added
- **Deadline shedding** (flag `TreeAlpacaObservatory.shed_expired_requests`, default
  off): requests already past their deadline are refused with `4004 TEMPORARY`
  before any device I/O.
- **Negative caching in `TreeCache`** (flag `TreeCache.negative_cache.*`, default
  off): failures (codes 2002/2003/4002/4005/4009) are served fail-fast per address
  with escalating TTL (1 s → 10 s, monotonic), one real probe per TTL; cache-served
  errors carry `from_negative_cache` and are not counted by the freezer toward 2003.
### Changed
- `TreeCache._known_values`: list → dict keyed by `str(address)`.
- Router drop paths (expired on arrival, solve timeout): throttled WARNING with
  counters instead of per-message ERROR.

## [2.4.0]
### Added
- **Mirror cell (M1) component**: kinds `mirrorcell` (interface contract, 3002) and
  `mirrorcellACC` (ASA, via the ACC focuser) — status/position/per-motor reads,
  movement and stop commands (never commanded on hardware yet, #31).
- Mirror-cell error model: motor fault → `4009` + `device_errno`; subsystem absent →
  `2002 CRITICAL`; invalid parameters → `4007`; non-`ok` acknowledgement → `4009`.

## [2.3.18]
### Added
- **Tertiary (M3) read-back**: GET-able `tertiarystatus` plus decomposed
  `nasmythport`, `angle`, `moving`, `motoron`, `portname` (physical AutoSlew ports).
- AutoSlew `ErrorRaised` and failed `selectnasmythport` acknowledgement → `4009`.
- Base `Tertiary` is an interface contract (every method → `3002 CRITICAL`).
### Changed
- `selectnasmythport_put` validates `Position` (→ `4007` on bad input).
### Dependencies
- ocabox-common ≥ 1.2.2 (`TreeStructureError` no longer drops `severity`).

## [2.3.17]
### Fixed
- `AlpacaConnector`: single long-lived aiohttp session per connector + DNS cache
  (was: new session and `getaddrinfo` per request — the hourly "loses all ALPACA
  hosts" wedge).
- `IrisCcdConnector`: UDP socket leak on timed-out commands (FD exhaustion).
### Changed
- Alpaca session: `ClientTimeout(total=10 s, connect=5 s)`, `limit_per_host=8`.
### Dependencies
- `aiodns` (async c-ares resolver on the event loop).

(Ran on production tic as "2.3.16" since 2026-06-25; renumbered on merge.)

## [2.3.16]
### Added
- Device-reported faults → `TreeOtherError(4009, NORMAL)` with `device_errno`
  (Alpaca numeric errors except busy `20072`; IRIS-CCD `RuntimeError`). Pilar not
  converted yet.
### Dependencies
- ocabox-common ≥ 1.2.1 (registers 4009).

## [2.3.15]
### Fixed
- `IrisCcdConnector` no longer swallows transient TCP failures (#20): transient IO →
  `4005 NORMAL`, device-replied errors → `2002 NORMAL`.
### Changed
- `PilarConnector`: `_TEMPORARY_IO_ERRORS` → `4005 NORMAL` (was TEMPORARY).
- `doc/errors.md`: "TEMPORARY vs NORMAL" subsection.

## [2.3.13]
### Added
- Andor `DRV_ACQUIRING (20072)` → `4008 TEMPORARY` ("device busy");
  `AlpacaError.error_number` retained.
### Dependencies
- ocabox-common 1.0.3 (registers 4008).

## [2.3.12]
### Fixed
- Cyclic-query bookkeeping fields stripped before forwarding to connectors
  (the leak froze caches via HTTP 400 on strict ASCOM drivers).

## [2.3.10]
### Added
- Safety cutoff switch in `TreeBaseRequestBlocker` for dome entry protection
- Configurable list of dangerous commands blocked when cutoff is engaged (slew, dome movement, mirror covers, tracking, motor control)
- New commands in `TreeBlockerAccessGrantor`: `engage_safety_cutoff`, `disengage_safety_cutoff`, `safety_cutoff_state`
- Dedicated bypass parameter `request_safety_cutoff_bypass_param` for manual control devices operated inside the dome
- Distinct error code 1005 for safety cutoff blocks (separate from access denied 1004)
- Default `safety_cutoff_list` in configuration with 17 blocked commands

## [2.2.0]
### Fixed
- Ensure `_on_subcontractor_return` is always called in `TreeBaseProvider`, preventing stale CyclicQuery cache
- Guard `_on_subcontractor_return` against its own exceptions so they do not replace the computed response
### Changed
- Directory structure: `comunication` → `communication`, `data_colection` → `data_collection`, `specialistic` → `specialized`
- Reorganized tree components, telescope devices, protocols, and utils into clean purpose-driven directories

## [2.1.1]
### Changed
- Dependencies version bump
- Restored proper error handling

## [2.1.0]
### Added
- Pilar protocol connector and configuration
- IRIS CCD protocol connector and configuration
- BESO spectrograph protocol connector
- Dummy protocol connector for testing
- Universal connector factory for multi-protocol support

## [2.0.0]
### Changed
- Refactor to be non-alpaca dependend
- directory structure refactored
### Added
- Support for non-alpaca components: Pilar, BESO, IRIS, etc. 
### Removed
- Resource manager
- Program runner
 

## [1.0.4]
### Changed
- Python 3.10 required
- Dependencies cleanup
- Default config and tree_build updated for development config

## [1.0.3]
### Added
- add `Tertiary` component to alpaca driver as new kind

## [1.0.2]
### Changed
- The application has been adapted to the new requirements in version 1.0.1 of `ocabox-common`.

## [1.0.1]
### Added
- Add new service request `reload_config`. This request reload configuration files and send it to NATS.

## [1.0.0]
### Added
- Project core files added and initialized.
- The first version of the project after separating the server part from the [ocabox](https://github.com/araucaria-project/ocabox) project. 
The change history before the split can be found in the ocabox project change history to version 1.0.17 .



[Unreleased]: https://github.com/araucaria-project/ocabox-server

[1.0.3]: https://github.com/araucaria-project/ocabox-server
