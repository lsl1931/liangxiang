"""Container health check: admin API and the public preview listener must both answer."""

from __future__ import annotations

import json
import sys
import urllib.request


def main() -> int:
    try:
        with urllib.request.urlopen("http://127.0.0.1:8787/api/health", timeout=3) as response:
            if response.status != 200:
                raise RuntimeError(f"admin health HTTP {response.status}")
            payload = json.loads(response.read().decode("utf-8"))
            if not payload.get("ok"):
                raise RuntimeError("admin health did not report ok")
        with urllib.request.urlopen("http://127.0.0.1:8788/robots.txt", timeout=3) as response:
            if response.status != 200:
                raise RuntimeError(f"public preview HTTP {response.status}")
    except Exception as exc:  # noqa: BLE001 - healthcheck must turn any failure into exit 1
        print(f"unhealthy: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
