import ctypes
import os
import socket
from pathlib import Path

from ..models import Problem

LOOP = "127.0.0.1"
ANY = "0.0.0.0"


def probe_bind(host, port, proto):
    """Raise the original OS error so user-facing checks can explain the failure."""
    typ = socket.SOCK_STREAM if proto == "tcp" else socket.SOCK_DGRAM
    with socket.socket(socket.AF_INET, typ) as sock:
        if proto == "tcp":
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        sock.bind((host, port))
        if proto == "tcp":
            sock.listen()


def can_bind(host, port, proto):
    try:
        probe_bind(host, port, proto)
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


def owned(pid, descriptors=None):
    """Compare actual kernel socket inodes, including Go dual-stack wildcard binds."""
    base = Path("/proc") / str(pid)
    found = set()
    try:
        inodes = {}
        for fd in (base / "fd").iterdir():
            try:
                link = str(fd.readlink())
            except FileNotFoundError:
                continue
            if link.startswith("socket:["):
                inodes[link[8:-1]] = int(fd.name)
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
                    endpoint = addr, int(port, 16), name[:3]
                    found.add(endpoint)
                    if descriptors is not None:
                        descriptors[endpoint] = inodes[cols[9]]
    except OSError:
        return set()
    return found


def hold_listeners(pid, required):
    """Keep our child Provider's listeners bound until Gateway isolation completes."""
    held = []
    try:
        duplicate = ctypes.CDLL(None, use_errno=True).pidfd_getfd
        handle = os.pidfd_open(pid)
        try:
            descriptors = {}
            owned(pid, descriptors)
            for host, port, proto in required:
                fd = duplicate(handle, descriptors[host, port, proto], 0)
                if fd < 0:
                    raise OSError
                sock = socket.socket(fileno=fd)
                held.append(sock)
                expected = socket.SOCK_STREAM if proto == "tcp" else socket.SOCK_DGRAM
                if sock.getsockname() != (host, port) or sock.type != expected:
                    raise OSError
                if proto == "tcp" and not sock.getsockopt(socket.SOL_SOCKET, socket.SO_ACCEPTCONN):
                    raise OSError
        finally:
            os.close(handle)
    except (AttributeError, KeyError, OSError):
        for sock in held:
            sock.close()
        return []
    return held
