"""Check real service responses directly or through the Vite proxy."""

import argparse
import json
import os
import sys
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen


def _port(value):
    text = str(value)
    if not text.isascii() or not text.isdigit() or not 1 <= int(text) <= 65535:
        raise argparse.ArgumentTypeError("Use a development port between 1 and 65535")
    return int(text)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--via-frontend", action="store_true")
    parser.add_argument("--frontend-port", type=_port, default=os.environ.get("FRONTEND_PORT", "5173"))
    parser.add_argument("--backend-port", type=_port, default=os.environ.get("BACKEND_PORT", "8000"))
    options = parser.parse_args()
    checks = [
        ("FastAPI", "http://127.0.0.1:8000/api/health", "/api/health", "smartstock-fastapi"),
        ("MySQL", "http://127.0.0.1:8000/api/health/database", "/api/health/database", "smartstock-mysql"),
        ("Redis", "http://127.0.0.1:8000/api/health/redis", "/api/health/redis", "smartstock-redis"),
        ("Node.js", "http://127.0.0.1:3001/health", "/integrations/health", "smartstock-nodejs"),
    ]
    failed = False
    for name, direct, proxy, expected in checks:
        url = f"http://127.0.0.1:{options.frontend_port}{proxy}" if options.via_frontend else direct.replace(":8000/", f":{options.backend_port}/")
        headers = {"Origin": f"http://127.0.0.1:{options.frontend_port}"} if options.via_frontend else {}
        try:
            with urlopen(Request(url, headers=headers), timeout=10) as response:
                body = json.loads(response.read(16384))
                if response.status != 200 or body.get("service") != expected or body.get("status") != "ok":
                    failed = True
                    print(f"FAIL {name}: unexpected health response")
                else:
                    print(f"OK {name}: HTTP 200, verified service identity and status")
        except HTTPError as error:
            failed = True
            print(f"UNAVAILABLE {name}: HTTP {error.code}")
        except (URLError, TimeoutError, OSError, ValueError, AttributeError):
            failed = True
            print(f"UNAVAILABLE {name}: connection failed or response was not valid JSON")
    return int(failed)


if __name__ == "__main__":
    sys.exit(main())
