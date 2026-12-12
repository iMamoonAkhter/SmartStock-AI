"""Check loopback port availability without stopping any existing service."""

import argparse
import os
from pathlib import Path
import socket
import sys

from dotenv import dotenv_values


ROOT = Path(__file__).resolve().parents[1]


def infrastructure_ports() -> list[int]:
    """Match Compose's environment overrides and root .env without printing values."""
    values = dotenv_values(ROOT / ".env")
    ports = []
    for key, default in (("MYSQL_HOST_PORT", "23306"), ("REDIS_HOST_PORT", "6379")):
        value = os.environ.get(key, values.get(key, default))
        if not value or not value.isdecimal() or not 1 <= int(value) <= 65535:
            raise ValueError(f"{key} must be a TCP port between 1 and 65535")
        ports.append(int(value))
    return ports


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--infrastructure", action="store_true", help="Only check configured MySQL and Redis ports"
    )
    parser.add_argument("--ports", type=int, nargs="+", help="Check custom configured ports")
    options = parser.parse_args()
    if options.ports:
        ports = options.ports
    else:
        try:
            configured_ports = infrastructure_ports()
        except ValueError as error:
            parser.error(str(error))
        ports = configured_ports if options.infrastructure else [5173, 8000, 3001, *configured_ports]
    if any(not 1 <= port <= 65535 for port in ports):
        parser.error("ports must be between 1 and 65535")
    blocked = False
    for port in ports:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
            if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
                probe.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
            try:
                probe.bind(("127.0.0.1", port))
            except OSError:
                blocked = True
                print(f"BLOCKED 127.0.0.1:{port}: occupied or reserved; no process was stopped.")
            else:
                print(f"AVAILABLE 127.0.0.1:{port}")
    return 1 if blocked else 0


if __name__ == "__main__":
    sys.exit(main())
