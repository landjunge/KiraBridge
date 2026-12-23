"""Allow ``python -m eos_dmx``."""

from .cli import main

if __name__ == "__main__":
    raise SystemExit(main())
