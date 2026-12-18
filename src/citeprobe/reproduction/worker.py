"""Run one isolated replay. Fail closed on attempts to resolve or connect to a host."""

import sys

from citeprobe.cli import main


def deny_network(event: str, args: tuple[object, ...]) -> None:
    if event in {"socket.connect", "socket.getaddrinfo", "socket.sendto", "socket.gethostbyname"}:
        raise SystemExit(f"Offline replay blocked {event}")


if __name__ == "__main__":
    sys.addaudithook(deny_network)
    raise SystemExit(main())
