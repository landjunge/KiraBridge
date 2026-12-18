"""Read the Eos patch over OSC and translate it to DMX addresses.

The ESF3D show file carries only the channel number in ``console_data``.
The authoritative DMX patch lives inside Eos and is exposed read-only via
``/eos/get/patch``.  Addresses are absolute (1-based, 512 slots per
universe), so ``address = 513`` means universe 2, offset 1.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass

from .osc import OscError, OscMessage, OscTcpClient

SLOTS_PER_UNIVERSE = 512

_LIST_RE = re.compile(
    r"^/eos/out/get/patch/(?P<channel>\d+)/(?P<part>\d+)/list/(?P<offset>\d+)/(?P<count>\d+)$"
)
_COUNT_ADDRESS = "/eos/out/get/patch/count"


def split_absolute(address: int) -> tuple[int, int]:
    """Split an absolute DMX address into (universe, 1-based offset)."""
    if address < 1:
        raise ValueError("absolute DMX address must be >= 1")
    return (address - 1) // SLOTS_PER_UNIVERSE + 1, (
        address - 1
    ) % SLOTS_PER_UNIVERSE + 1


def absolute_address(universe: int, offset: int) -> int:
    """Combine universe and 1-based offset into an absolute address."""
    if universe < 1 or not 1 <= offset <= SLOTS_PER_UNIVERSE:
        raise ValueError("invalid universe/offset")
    return (universe - 1) * SLOTS_PER_UNIVERSE + offset


@dataclass(frozen=True)
class DmxRange:
    """A contiguous address range on one or more universes."""

    universe: int
    offset: int
    footprint: int

    @property
    def end_offset(self) -> int:
        return self.offset + self.footprint - 1

    def addresses(self) -> Iterable[tuple[int, int]]:
        current = absolute_address(self.universe, self.offset)
        for step in range(self.footprint):
            yield split_absolute(current + step)


@dataclass
class PatchEntry:
    """One patch record (one part of one channel)."""

    channel: int
    part: int
    uid: str = ""
    label: str = ""
    manufacturer: str = ""
    fixture_type: str = ""
    address: int = 0
    intensity_address: int = 0
    level: int = 0
    gel: str = ""
    texts: tuple[str, ...] = ()
    part_count: int = 1
    end_address: int = 0
    source: str = "/eos/get/patch"

    @property
    def range(self) -> DmxRange | None:
        if self.address < 1 or self.end_address < self.address:
            return None
        universe, offset = split_absolute(self.address)
        return DmxRange(universe, offset, self.end_address - self.address + 1)

    @property
    def intensity_range(self) -> DmxRange | None:
        if self.intensity_address < 1:
            return None
        universe, offset = split_absolute(self.intensity_address)
        return DmxRange(universe, offset, 1)

    def addresses(self) -> Iterable[tuple[int, int]]:
        rng = self.range
        return rng.addresses() if rng else ()


class PatchTable:
    """All patch records of one show, indexed by channel and address."""

    def __init__(self, entries: Sequence[PatchEntry] = ()) -> None:
        self.entries: list[PatchEntry] = list(entries)
        self.complete = True
        self.missing_count = 0
        self._coverage: dict[tuple[int, int], PatchEntry] | None = None

    def by_channel(self) -> dict[int, list[PatchEntry]]:
        result: dict[int, list[PatchEntry]] = {}
        for entry in self.entries:
            result.setdefault(entry.channel, []).append(entry)
        return result

    def address_owner(
        self, universe: int, offset: int
    ) -> tuple[PatchEntry, int] | None:
        """Return the entry and slot index (0-based) that owns an address."""
        absolute = absolute_address(universe, offset)
        if self._coverage is None:
            self._coverage = self.coverage()
        entry = self._coverage.get((universe, offset))
        if entry is None:
            return None
        return entry, absolute - entry.address

    def coverage(self) -> dict[tuple[int, int], PatchEntry]:
        result: dict[tuple[int, int], PatchEntry] = {}
        for entry in self.entries:
            for address in entry.addresses():
                result.setdefault(address, entry)
        return result

    def __len__(self) -> int:
        return len(self.entries)

    def __iter__(self):
        return iter(self.entries)


def _assemble_list(parts: list[tuple[int, int, tuple]]) -> tuple | None:
    """Join ``/list/<offset>/<count>`` packets into one argument tuple.

    Each packet carries record arguments starting at ``offset``; ``count`` is
    the total record length (including the list index at position 0).
    """
    if not parts:
        return None
    parts = sorted(parts, key=lambda part: part[0])
    counts = {part[1] for part in parts}
    if len(counts) != 1:
        return None
    assembled: list = []
    for offset, _count, args in parts:
        if offset != len(assembled):
            return None
        assembled.extend(args)
    if len(assembled) != counts.pop():
        return None
    return tuple(assembled)


def parse_patch_messages(
    messages: Iterable[OscMessage],
) -> dict[tuple[int, int], PatchEntry]:
    """Parse patch list replies into ``(channel, part) -> PatchEntry``."""
    chunks: dict[tuple[int, int], list[tuple[int, int, tuple]]] = {}
    for message in messages:
        match = _LIST_RE.match(message.address)
        if not match:
            continue
        key = (int(match["channel"]), int(match["part"]))
        chunks.setdefault(key, []).append(
            (int(match["offset"]), int(match["count"]), message.args)
        )

    entries: dict[tuple[int, int], PatchEntry] = {}
    for key, parts in chunks.items():
        record = _assemble_list(parts)
        if record is None or len(record) < 21:
            continue
        # record[0] is the list index; the remaining 20 fields follow the
        # documented patch layout.
        (
            uid,
            label,
            manufacturer,
            fixture_type,
            address,
            intensity_address,
            level,
            gel,
            *rest,
        ) = record[1:]
        if not isinstance(address, int) or not isinstance(intensity_address, int):
            continue
        texts = tuple(str(value) for value in rest[:10])
        part_count = rest[10] if len(rest) > 10 else 1
        end_address = rest[11] if len(rest) > 11 else address
        entries[key] = PatchEntry(
            channel=key[0],
            part=key[1],
            uid=str(uid),
            label=str(label),
            manufacturer=str(manufacturer),
            fixture_type=str(fixture_type),
            address=address,
            intensity_address=intensity_address,
            level=level if isinstance(level, int) else 0,
            gel=str(gel),
            texts=texts,
            part_count=part_count
            if isinstance(part_count, int) and part_count > 0
            else 1,
            end_address=end_address if isinstance(end_address, int) else address,
        )
    return entries


def query_count(client: OscTcpClient) -> int:
    replies = client.request_until_ping("/eos/get/patch/count")
    for message in replies:
        if message.address == _COUNT_ADDRESS and message.args:
            value = message.args[0]
            if isinstance(value, int):
                return value
    raise OscError("patch count not found in reply")


def read_patch(
    host: str = "127.0.0.1",
    port: int = 3037,
    *,
    user: int | None = 90,
    timeout: float = 5.0,
    expected_show: str | None = None,
) -> PatchTable:
    """Read every patch record (channel part) from a running Eos.

    ``/eos/get/patch/count`` counts patch records including parts, not distinct
    channels.  ``expected_show`` verifies the show name from the connection's
    initial state burst before any patch record is trusted.
    """
    with OscTcpClient(host, port, timeout=timeout) as client:
        if user is not None:
            client.set_user(user)
        if expected_show is not None and client.show_name != expected_show:
            raise OscError(
                f"show changed: expected {expected_show!r}, got {client.show_name!r}"
            )
        count = query_count(client)
        if count <= 0:
            return PatchTable()

        requests = [(f"/eos/get/patch/index/{i}", ()) for i in range(count)]
        replies = client.request_batch_until_ping(requests, timeout=timeout)
        entries = parse_patch_messages(replies)
        if len(entries) < count:
            # Fallback for Eos builds that spell the index query with '='.
            requests = [(f"/eos/get/patch/index={i}", ()) for i in range(count)]
            replies = client.request_batch_until_ping(requests, timeout=timeout)
            entries.update(parse_patch_messages(replies))

        # Read additional parts where the base record announces more than one.
        extra_requests: list[tuple] = []
        for (channel, part), entry in list(entries.items()):
            if part not in (0, 1):
                continue
            for extra in range(2, entry.part_count + 1):
                if (channel, extra) not in entries:
                    extra_requests.append((f"/eos/get/patch/{channel}/{extra}", ()))
        if extra_requests:
            replies = client.request_batch_until_ping(extra_requests, timeout=timeout)
            entries.update(parse_patch_messages(replies))

        table = PatchTable([entries[key] for key in sorted(entries)])
        if len(table.entries) < count:
            table.complete = False
            table.missing_count = count - len(table.entries)
        return table
