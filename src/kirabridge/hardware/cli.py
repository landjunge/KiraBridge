import argparse
import json

from kirabridge.bridge_core.models import BridgeError
from kirabridge.hardware.registry import registered_adapters


def configure_parser(parser: argparse.ArgumentParser) -> None:
    actions = parser.add_subparsers(dest="action", required=True)
    actions.add_parser("list", help="List available adapters and their operation schemas")
    read = actions.add_parser("read", help="Read a device through a registered adapter")
    write = actions.add_parser("write", help="Apply an explicit device operation")
    for action in (read, write):
        action.add_argument("adapter", help="Adapter ID from 'hardware list'")
        action.add_argument("target", help="Device address or identifier used by the adapter")
        action.add_argument("--options", default="{}", help="Operation options as a JSON object")
    write.add_argument("operation", help="Write operation ID from 'hardware list'")


async def execute(args):
    adapters = registered_adapters()
    if args.action == "list":
        return {"adapters": [adapter.describe() for adapter in adapters.values()]}
    adapter = adapters.get(args.adapter)
    if adapter is None:
        raise BridgeError("unknown_hardware_adapter", "See 'kirabridge hardware list'")
    options = json.loads(args.options)
    if not isinstance(options, dict):
        raise ValueError("hardware options must be a JSON object")
    if args.action == "write":
        operation = next((op for op in adapter.write_operations if op.id == args.operation), None)
        if operation is None:
            raise BridgeError("unknown_hardware_operation", "See 'kirabridge hardware list'")
        observation = await operation.write(args.target, options)
        return {
            **observation.data,
            "adapter": adapter.id,
            "operation": operation.id,
            "status": observation.status,
        }
    observation = await adapter.read(args.target, options)
    return {**observation.data, "adapter": adapter.id, "status": observation.status}
