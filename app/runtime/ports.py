import socket
from pathlib import Path

from ..models import Problem

LOOP = "127.0.0.1"
ANY = "0.0.0.0"


def can_bind(host, port, proto):
    typ = socket.SOCK_STREAM if proto == "tcp" else socket.SOCK_DGRAM
    with socket.socket(socket.AF_INET, typ) as sock:
        try:
            if proto == "tcp":
                sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            sock.bind((host, port))
            if proto == "tcp":
                sock.listen()
        except OSError:
            return False
    return True


def available(host, port, udp=True):
    return can_bind(host, port, "tcp") and (not udp or can_bind(host, port, "udp"))


class Allocator:
    def __init__(self, web_port):
        self.web = web_port
        self.cursor = 10000
        self.reserved = set()
        self.references = {}

    def take(self):
        used = self.reserved.union(*self.references.values(), {self.web})
        for _ in range(55536):
            p = self.cursor
            self.cursor = 10000 if p == 65535 else p + 1
            if p not in used and available(LOOP, p):
                self.reserved.add(p)
                return p
        raise Problem("内部端口已耗尽", 503, "ports_exhausted")


def owned(pid):
    """Compare actual kernel socket inodes, including Go dual-stack wildcard binds."""
    base = Path("/proc") / str(pid)
    found = set()
    try:
        inodes = set()
        for fd in (base / "fd").iterdir():
            try:
                link = str(fd.readlink())
            except FileNotFoundError:
                continue
            if link.startswith("socket:["):
                inodes.add(link[8:-1])
        for name in ("tcp", "tcp6", "udp", "udp6"):
            path = base / "net" / name
            if not path.exists():
                continue
            for line in path.read_text().splitlines()[1:]:
                cols = line.split()
                if cols[9] not in inodes or cols[3] != ("0A" if name.startswith("tcp") else "07"):
                    continue
                host, port = cols[1].split(":")
                addr = {"0100007F": LOOP, "00000000": ANY, "0" * 32: ANY}.get(host)
                if addr:
                    found.add((addr, int(port, 16), name[:3]))
    except OSError:
        return set()
    return found
