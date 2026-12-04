from collections.abc import Awaitable, Callable, Iterable
from dataclasses import dataclass
from typing import Any, Generic, TypeVar

from pydantic import BaseModel

ReadOptions = TypeVar("ReadOptions", bound=BaseModel)
WriteOptions = TypeVar("WriteOptions", bound=BaseModel)


@dataclass(frozen=True)
class HardwareObservation:
    status: str
    data: dict[str, Any]


@dataclass(frozen=True)
class HardwareWriteOperation(Generic[WriteOptions]):
    id: str
    name: str
    options: type[WriteOptions]
    writer: Callable[[str, WriteOptions], Awaitable[HardwareObservation]]

    async def write(self, target: str, options: dict[str, Any]) -> HardwareObservation:
        return await self.writer(target, self.options.model_validate(options))

    def describe(self) -> dict[str, Any]:
        return {"id": self.id, "name": self.name, "options": self.options.model_json_schema()}


@dataclass(frozen=True)
class HardwareAdapter(Generic[ReadOptions]):
    """Device-specific options and reader. A complete observation has status `ready`."""

    id: str
    name: str
    transport: str
    capabilities: tuple[str, ...]
    read_options: type[ReadOptions]
    reader: Callable[[str, ReadOptions], Awaitable[HardwareObservation]]
    write_operations: tuple[HardwareWriteOperation[Any], ...] = ()

    async def read(self, target: str, options: dict[str, Any]) -> HardwareObservation:
        return await self.reader(target, self.read_options.model_validate(options))

    def describe(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "name": self.name,
            "transport": self.transport,
            "capabilities": list(self.capabilities),
            "read_options": self.read_options.model_json_schema(),
            "write_operations": [operation.describe() for operation in self.write_operations],
        }


def build_registry(adapters: Iterable[HardwareAdapter[Any]]) -> dict[str, HardwareAdapter[Any]]:
    registry = {}
    for adapter in adapters:
        if adapter.id in registry:
            raise ValueError(f"duplicate hardware adapter ID: {adapter.id}")
        if len({operation.id for operation in adapter.write_operations}) != len(
            adapter.write_operations
        ):
            raise ValueError(f"duplicate operation ID in hardware adapter: {adapter.id}")
        registry[adapter.id] = adapter
    return registry


def registered_adapters() -> dict[str, HardwareAdapter[Any]]:
    from kirabridge.hardware.ui24r import ADAPTER

    return build_registry((ADAPTER,))
