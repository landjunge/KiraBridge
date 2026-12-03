from collections.abc import Awaitable, Callable, Iterable
from dataclasses import dataclass
from typing import Any, Generic, TypeVar

from pydantic import BaseModel

ReadOptions = TypeVar("ReadOptions", bound=BaseModel)


@dataclass(frozen=True)
class HardwareObservation:
    status: str
    data: dict[str, Any]


@dataclass(frozen=True)
class HardwareAdapter(Generic[ReadOptions]):
    """Device-specific options and reader. A complete observation has status `ready`."""

    id: str
    name: str
    transport: str
    capabilities: tuple[str, ...]
    read_options: type[ReadOptions]
    reader: Callable[[str, ReadOptions], Awaitable[HardwareObservation]]

    async def read(self, target: str, options: dict[str, Any]) -> HardwareObservation:
        return await self.reader(target, self.read_options.model_validate(options))

    def describe(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "name": self.name,
            "transport": self.transport,
            "capabilities": list(self.capabilities),
            "read_options": self.read_options.model_json_schema(),
        }


def build_registry(adapters: Iterable[HardwareAdapter[Any]]) -> dict[str, HardwareAdapter[Any]]:
    registry = {}
    for adapter in adapters:
        if adapter.id in registry:
            raise ValueError(f"duplicate hardware adapter ID: {adapter.id}")
        registry[adapter.id] = adapter
    return registry


def registered_adapters() -> dict[str, HardwareAdapter[Any]]:
    from kirabridge.hardware.ui24r import ADAPTER

    return build_registry((ADAPTER,))
