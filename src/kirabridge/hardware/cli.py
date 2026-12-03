import argparse
import json

from kirabridge.bridge_core.models import BridgeError
from kirabridge.hardware.registry import registered_adapters


def configure_parser(parser: argparse.ArgumentParser) -> None:
    actions = parser.add_subparsers(dest="action", required=True)
    actions.add_parser("list", help="List available adapters and their read options")
    read = actions.add_parser("read", help="Read a device through a registered adapter")
    read.add_argument("adapter", help="Adapter ID from 'hardware list'")
    read.add_argument("target", help="Device address or identifier used by the adapter")
    read.add_argument("--options", default="{}", help="Adapter read options as a JSON object")


async def execute(args):
    adapters = registered_adapters()
    if args.action == "list":
        return {"adapters": [adapter.describe() for adapter in adapters.values()]}
    adapter = adapters.get(args.adapter)
    if adapter is None:
        raise BridgeError("unknown_hardware_adapter", "See 'kirabridge hardware list'")
    options = json.loads(args.options)
    if not isinstance(options, dict):
        raise ValueError("hardware read options must be a JSON object")
    observation = await adapter.read(args.target, options)
    return {**observation.data, "adapter": adapter.id, "status": observation.status}
