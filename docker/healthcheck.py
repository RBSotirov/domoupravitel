import json
import os
import sys
import urllib.request


def pick_host(raw: str | None) -> str:
    if not raw:
        return "localhost"
    host = raw.split(",")[0].strip()
    if host == "*":
        return "localhost"
    host = host.lstrip(".")
    return host or "localhost"


def main() -> int:
    host = pick_host(os.environ.get("DJANGO_ALLOWED_HOSTS"))
    request = urllib.request.Request("http://127.0.0.1:8000/healthz", headers={"Host": host})
    try:
        with urllib.request.urlopen(request, timeout=4) as response:
            if response.status != 200:
                return 1
            return 0 if json.loads(response.read()).get("status") == "ok" else 1
    except Exception:
        return 1


if __name__ == "__main__":
    sys.exit(main())
