"""Local Mihomo probes. Run inside a fresh network namespace per spec/04."""

import base64
import contextlib
import os
import re
import secrets
import socket
import socketserver
import ssl
import struct
import subprocess
import sys
import tempfile
import threading
import time
import uuid
from pathlib import Path

import requests
import yaml

BIN = str(Path(sys.argv[1]).resolve())
HOST = "127.0.0.1"
SECRET = secrets.token_hex()
SESSION = requests.Session()
SESSION.trust_env = False
SESSION.headers["Authorization"] = "Bearer " + SECRET
failures = []


def check(label, actual, want):
    print("OK" if actual == want else "FAIL", label, repr(actual), flush=True)
    if actual != want:
        failures.append((label, actual, want))


def tcp(port):
    return socket.create_connection((HOST, port), 2)


def pack(port):
    return b"\x01" + socket.inet_aton(HOST) + struct.pack("!H", port)


def read(s, n):
    data = b""
    while len(data) < n:
        part = s.recv(n - len(data))
        if not part:
            raise EOFError
        data += part
    return data


def serve(server):
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server.server_address[1]


class Server(socketserver.ThreadingTCPServer):
    daemon_threads = True
    allow_reuse_address = True


class Echo(socketserver.BaseRequestHandler):
    def handle(self):
        with contextlib.suppress(OSError, EOFError):
            self.request.settimeout(30)
            while True:
                self.request.sendall(read(self.request, 1))


class Peer(socketserver.BaseRequestHandler):
    """Only emulate the two local test destinations. Never dial any host."""

    def handle(self):
        with contextlib.suppress(OSError, EOFError, ValueError):
            self.run()

    def run(self):
        s, node = self.request, self.server.node
        s.settimeout(60)
        read(s, read(s, 2)[1])
        s.sendall(b"\x05\x00")
        cmd = read(s, 3)[1]
        kind = read(s, 1)[0]
        read(s, read(s, 1)[0] if kind == 3 else 4 if kind == 1 else 16)
        dest = int.from_bytes(read(s, 2), "big")
        if cmd == 3:
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as u:
                u.bind((HOST, 0))
                u.settimeout(60)
                s.sendall(b"\x05\0\0" + pack(u.getsockname()[1]))
                while True:
                    data, addr = u.recvfrom(4096)
                    packets[node] += 1
                    u.sendto(data[:-1] + node.encode(), addr)
        if dest == https_port:
            hits[node] += 1
        if status[node] == 0:
            s.sendall(b"\x05\x05\0" + pack(0))
            return
        s.sendall(b"\x05\0\0" + pack(0))
        if dest == https_port:
            with tls.wrap_socket(s, server_side=True) as conn:
                data = b""
                while b"\r\n\r\n" not in data:
                    data += read(conn, 1)
                time.sleep(delay[node])
                conn.sendall(
                    f"HTTP/1.1 {status[node]} Test\r\nContent-Length: 0\r\nConnection: close\r\n\r\n".encode()
                )
        elif dest == echo:
            while read(s, 1):
                s.sendall(node.encode())


allocated = set()
packets = {k: 0 for k in "ABCD"}


def port(public=False):
    while True:
        with socket.socket() as s:
            s.bind((HOST, 0))
            value = s.getsockname()[1] if not public else 2000 + secrets.randbelow(7999)
        if value not in allocated:
            allocated.add(value)
            return value


def listener(name, target="DIRECT", kind="mixed", **opts):
    return dict(name=name, type=kind, listen=HOST, port=port(), proxy=target, **opts)


def config(**kw):
    return {
        "allow-lan": False,
        "log-level": "info",
        "ipv6": False,
        "rules": ["MATCH,REJECT"],
        "profile": {"store-selected": False},
        **kw,
    }


def write(folder, cfg):
    d = root / folder
    d.mkdir(exist_ok=True)
    path = d / "config.yaml"
    path.write_text(yaml.safe_dump(cfg, sort_keys=False))
    return [BIN, "-d", str(d), "-f", str(path)]


def api(ctrl, path, **kw):
    return SESSION.request(
        "PUT" if "json" in kw else kw.pop("method", "GET"),
        f"http://{HOST}:{ctrl}/" + path,
        timeout=3,
        **kw,
    )


def wait(fn, seconds=5):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        try:
            if fn():
                return True
        except (OSError, requests.RequestException, KeyError):
            pass
        time.sleep(0.08)
    return False


@contextlib.contextmanager
def core(folder, cfg):
    ctrl = port()
    cmd = write(
        folder, {**cfg, "external-controller": f"{HOST}:{ctrl}", "secret": SECRET}
    )
    subprocess.run(cmd + ["-t"], capture_output=True, check=True, timeout=6)
    proc = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.STDOUT)
    try:
        if (
            not wait(lambda: proc.poll() is not None or api(ctrl, "version").ok)
            or proc.poll() is not None
        ):
            raise RuntimeError(folder + " startup failed")
        print(folder, proc.pid, ctrl, flush=True)
        time.sleep(0.15)
        yield ctrl
    finally:
        proc.terminate()
        try:
            proc.wait(4)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait()
            raise
        free(ctrl, socket.SOCK_STREAM)
        for li in cfg.get("listeners", []) if folder != "busy" else []:
            free(li["port"], socket.SOCK_STREAM)
            free(li["port"], socket.SOCK_DGRAM)


def free(p, kind):
    with socket.socket(socket.AF_INET, kind) as s:
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        s.bind((HOST, p))


def tunnel(li, mode="socks", password=None, udp=False, dest=None):
    s = tcp(li["port"])
    try:
        if mode == "http":
            token = base64.b64encode(f"u:{password}".encode()).decode()
            s.sendall(
                f"CONNECT {HOST}:{echo} HTTP/1.1\r\nHost: {HOST}:{echo}\r\nProxy-Authorization: Basic {token}\r\n\r\n".encode()
            )
            data = b""
            while not data.endswith(b"\r\n\r\n"):
                data += read(s, 1)
            if b" 200 " not in data:
                raise ValueError
        else:
            s.sendall(b"\x05\x02\0\x02")
            method = read(s, 2)[1]
            if method == 2:
                pw = password.encode()
                s.sendall(b"\x01\x01u" + bytes([len(pw)]) + pw)
                if read(s, 2)[1]:
                    raise ValueError
            elif method:
                raise ValueError
            s.sendall(
                bytes([5, 3 if udp else 1, 0]) + pack(0 if udp else (dest or echo))
            )
            reply = read(s, 10)
            if reply[1]:
                raise ValueError
            if udp:
                return s, int.from_bytes(reply[-2:], "big")
        return s
    except Exception:
        s.close()
        raise


def ping(s):
    try:
        s.sendall(b"X")
        return read(s, 1).decode()
    except (OSError, EOFError):
        return "-"


def probe(*args):
    try:
        with tunnel(*args) as s:
            return ping(s)
    except (OSError, EOFError, ValueError):
        return "-"


def udp_session(li):
    ctrl, relay = tunnel(li, udp=True)
    udp = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    udp.settimeout(1)
    udp.connect((HOST, relay))
    return ctrl, udp


def datagram(u):
    try:
        u.send(b"\0\0\0" + pack(echo) + b"X")
        return u.recv(4096)[-1:].decode()
    except OSError:
        return "-"


class Datagram(socketserver.BaseRequestHandler):
    def handle(self):
        data, sock = self.request
        sock.sendto(data, self.client_address)


def pair(li, password=None):
    with tunnel(li, password=password) as t:
        ctrl, relay = tunnel(li, password=password, udp=True)
        with ctrl, socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as u:
            u.settimeout(1)
            u.connect((HOST, relay))
            return ping(t) + datagram(u)


def public(name, kind, **opts):
    return dict(listener(name, kind=kind, **opts), listen="0.0.0.0", port=port(True))


def direct(include_conflicts=True):
    inbound, clients, routes = [], [], []
    for kind in ("http", "socks", "mixed"):
        for auth in (False, True):
            users = [{"username": "u", "password": SECRET}] if auth else []
            inbound.append(public(kind + str(auth), kind, users=users, udp=True))
    for cipher in (
        "aes-256-gcm",
        "aes-128-gcm",
        "aes-192-gcm",
        "chacha20-ietf-poly1305",
        "xchacha20-ietf-poly1305",
    ):
        li = public(cipher, "shadowsocks", cipher=cipher, password=SECRET, udp=True)
        inbound.append(li)
        for bad in (False, True):
            name = "client-" + cipher + str(bad)
            clients.append(
                {
                    "type": "ss",
                    "name": name,
                    "server": HOST,
                    "port": li["port"],
                    "udp": True,
                    "cipher": cipher,
                    "password": secrets.token_hex() if bad else SECRET,
                }
            )
            routes.append(listener("in-" + name, name, udp=True))
    for network in ("tcp", "ws"):
        for aid in (0, 64):
            uid = str(uuid.uuid4())
            opts = {"ws-path": "/demo"} if network == "ws" else {}
            li = public(
                network + str(aid),
                "vmess",
                users=[{"username": "u", "uuid": uid, "alterId": aid}],
                **opts,
            )
            inbound.append(li)
            for bad in (False, True):
                name = "client-" + li["name"] + str(bad)
                opts = {"ws-opts": {"path": "/demo"}} if network == "ws" else {}
                clients.append(
                    dict(
                        type="vmess",
                        name=name,
                        server=HOST,
                        port=li["port"],
                        network=network,
                        uuid=str(uuid.uuid4()) if bad else uid,
                        alterId=aid,
                        cipher="auto",
                        **opts,
                    )
                )
                routes.append(listener("in-" + name, name))
    with core("direct", config(listeners=inbound)):
        for li in inbound[:6]:
            kind = li["type"]
            pw = SECRET if li["users"] else None
            for mode in ("http", "socks") if kind == "mixed" else (kind,):
                check(li["name"] + mode, probe(li, mode, pw), "X")
                if pw:
                    check("invalid", probe(li, mode, "other"), "-")
            if kind != "http":
                check("UDP " + li["name"], pair(li, pw), "XX")
        with core("client", config(proxies=clients, listeners=routes)):
            for cli, route in zip(clients, routes):
                bad = cli["name"].endswith("True")
                both = cli["type"] == "ss" and not bad
                check(
                    cli["name"],
                    pair(route) if both else probe(route),
                    "-" if bad else "XX" if both else "X",
                )
    if not include_conflicts:
        return
    for kind in (socket.SOCK_STREAM, socket.SOCK_DGRAM):
        li = public("busy", "mixed", udp=True)
        with socket.socket(socket.AF_INET, kind) as occupied:
            occupied.bind(("0.0.0.0", li["port"]))
            if kind == socket.SOCK_STREAM:
                occupied.listen()
            ci = config(listeners=[li])
            with core("busy", ci) as c:
                check("occupied API " + kind.name, api(c, "version").status_code, 200)
                check(
                    "occupied transfer",
                    probe(li) if kind == socket.SOCK_STREAM else pair(li),
                    "-" if kind == socket.SOCK_STREAM else "X-",
                )
        free(li["port"], kind)


def node(name, p, host=HOST):
    return {"name": name, "type": "socks5", "server": host, "port": p, "udp": True}


def gateway(entries, ins, default="A"):
    group = dict(
        name="pick",
        type="select",
        proxies=list(entries),
        **{"default-selected": default},
    )
    return config(
        proxies=[node(n, li["port"]) for n, li in entries.items()],
        listeners=ins,
        **{"proxy-groups": [group]},
    )


def current(c):
    return api(c, "proxies/pick").json()["now"]


def select(c, name):
    return api(c, "proxies/pick", json={"name": name}).status_code


def health(li):
    with tunnel(li, dest=https_port) as raw:
        ctx = ssl.create_default_context(cafile=str(root / "cert.pem"))
        with ctx.wrap_socket(raw, server_hostname=HOST) as s:
            s.settimeout(0.3)
            s.sendall(
                b"GET /check HTTP/1.1\r\nHost: localhost\r\nConnection: close\r\n\r\n"
            )
            try:
                return int(read(s, 12).split()[1])
            except TimeoutError:
                return "timeout"


def fixed(c, entries):
    for name, li in entries.items():
        check("provider " + name, pair(li), name * 2)
    front = public("front", "socks", udp=True)
    front["proxy"] = "pick"
    with core("gateway", gateway(entries, [front])) as g:
        for name in entries:
            check("choose", select(g, name), 204)
            check("through gateway " + name, pair(front), name * 2)
    for name, li in entries.items():
        for code, seconds, expected in [
            (204, 0, 204),
            (503, 0, 503),
            (204, 0.8, "timeout"),
        ]:
            status[name], delay[name] = code, seconds
            before = hits.copy()
            check("Python " + name, health(li), expected)
            res = api(
                c,
                "proxies/" + name + "/delay",
                params={
                    "url": f"https://{HOST}:{https_port}/check",
                    "timeout": 300,
                    "expected": "204",
                },
            )
            alive = api(c, "proxies/" + name).json()["extra"][
                f"https://{HOST}:{https_port}/check"
            ]["alive"]
            check(
                "delay API " + name,
                (res.status_code, "delay" in res.json(), alive),
                (504, False, False) if seconds else (200, True, code == 204),
            )
            check("only selected", hits, {**before, name: before[name] + 2})
        delay[name] = 0


def validate():
    good = dict(
        type="vmess",
        name="nested",
        server=HOST,
        port=port(),
        uuid=str(uuid.uuid4()),
        alterId=0,
        cipher="auto",
        network="ws",
        **{"ws-opts": {"path": "/demo"}},
    )
    nodes = [
        good,
        dict(good, name="bad1", type="invalidkind"),
        dict(good, name="bad2", port="invalid"),
    ]

    def inspect(cfg):
        ret = subprocess.run(
            write("cli", cfg) + ["-t"],
            check=False,
            capture_output=True,
            text=True,
            timeout=5,
        )
        if ret.returncode == 0:
            return "ok"
        match = re.search(r"proxy (\d+)", ret.stdout + ret.stderr, re.IGNORECASE)
        return int(match[1]) if match else "stop"

    for indexes, want in [([0, 1, 2], 1), ([1], 0), ([0, 2], 1), ([2], 0), ([0], "ok")]:
        check(
            "CLI " + str(indexes),
            inspect(config(proxies=[nodes[i] for i in indexes])),
            want,
        )
    check("global", inspect(config(proxies=[good], rules=["MATCH,missing"])), "stop")


class Resolver(socketserver.BaseRequestHandler):
    """Answer A queries for node.test only."""

    def handle(self):
        data, sock = self.request
        end = data.index(b"\0", 12) + 5
        question = data[12:end]
        if question[:-4].lower() != b"\x04node\x04test\x00":
            return
        answer = b""
        if question[-4:] == b"\0\1\0\1":
            self.server.queries += 1
            answer = b"\xc0\x0c\0\1\0\1\0\0\0\x05\0\4" + socket.inet_aton(
                self.server.address
            )
        sock.sendto(
            data[:2]
            + struct.pack("!5H", 0x8180, 1, int(bool(answer)), 0, 0)
            + question
            + answer,
            self.client_address,
        )


def sources():
    with contextlib.ExitStack() as stack:
        entries = {}
        resolvers = []
        for marker, host in [("C", "127.0.0.2"), ("D", "127.0.0.3")]:
            peer = stack.enter_context(Server((host, dnsport), Peer))
            peer.node = marker
            serve(peer)
            li = listener("same", "A", "socks", udp=True)
            dns = stack.enter_context(socketserver.UDPServer((HOST, 0), Resolver))
            dns.address = host
            dns.queries = 0
            resolvers.append(dns)
            ns = [f"{HOST}:{serve(dns)}"]
            cfg = config(
                proxies=[node("A", dnsport, "node.test")],
                listeners=[li],
                dns={"enable": True, "nameserver": ns, "proxy-server-nameserver": ns},
            )
            stack.enter_context(core("source" + marker, cfg))
            entries[marker] = li
        ins = listener("cross", "pick", udp=True)
        with core("cross", gateway(entries, [ins], "C")) as g:
            validate()
            for marker in "CDC":
                check("cross select", select(g, marker), 204)
                check("same domain " + marker, pair(ins), marker * 2)
            check("both DNS queried", [r.queries > 0 for r in resolvers], [True, True])


def shared(entries):
    m1, m2, x = [listener(n, "pick", udp=True) for n in ("m1", "m2", "x")]
    with (
        core("M", gateway(entries, [m1, m2])) as m,
        core("X", gateway(entries, [x])) as other,
        contextlib.ExitStack() as stack,
    ):
        ts = [stack.enter_context(tunnel(li)) for li in (m1, m2, x)]
        us = []
        for li in (m1, m2, x):
            ctrl, u = udp_session(li)
            stack.enter_context(ctrl)
            us.append(stack.enter_context(u))

        def live():
            return "".join(map(ping, ts)) + "".join(map(datagram, us))

        check("baseline", live(), "AAAAAA")
        check("reselect", select(m, "A"), 204)
        check("invalid", select(m, "missing") >= 400, True)
        check("unchanged", live(), "AAAAAA")
        # Drop the PUT result at the caller. Deny the first read and cleanup.
        select(m, "B")
        denied = {"Authorization": "Bearer invalid"}
        check("unknown", api(m, "proxies/pick", headers=denied).status_code, 401)
        check("read back", (current(m), current(other)), ("B", "A"))
        check(
            "cleanup denied",
            api(m, "connections", method="DELETE", headers=denied).status_code,
            401,
        )
        check("old before cleanup", live(), "AAAAAA")
        check("new despite failed cleanup", probe(m1), "B")
        check("cleanup", api(m, "connections", method="DELETE").status_code, 204)
        time.sleep(0.2)
        check("after cleanup", live(), "--ABBA")
        check("fresh", [pair(i) for i in (m1, m2, x)], ["BB", "BB", "AA"])
    for pool, default in [(entries, "A"), (entries, "B"), ({"A": entries["A"]}, "A")]:
        with core("M", gateway(pool, [m1], default)) as m:
            ctrl, u = udp_session(m1)
            with ctrl, u:
                u.settimeout(3)
                start = time.monotonic()
                before = packets.copy()
                check("startup", (current(m), probe(m1)), (default, default))
                check("startup UDP", [datagram(u) for _ in range(3)], [default] * 3)
                print("startup elapsed", round(time.monotonic() - start, 3))
                print("startup packets at peer", packets[default] - before[default])


def faults(entries, cfg):
    a, b = entries.values()
    ins = listener("fault", "pick", udp=True)

    def reload_provider(c, new):
        path = write(
            "reload", {**new, "external-controller": f"{HOST}:{c}", "secret": SECRET}
        )[-1]
        # Inline data avoids loading a path outside the core directory.
        check(
            "reload",
            api(c, "configs", json={"payload": Path(path).read_text()}).status_code,
            204,
        )
        time.sleep(0.2)

    with contextlib.ExitStack() as cleanup:
        provider = contextlib.ExitStack()
        cleanup.enter_context(provider)
        c = provider.enter_context(core("provider", cfg))
        g = cleanup.enter_context(core("faultG", gateway(entries, [ins])))
        for ctrl in (c, g):
            check(
                "control denied",
                api(
                    ctrl, "version", headers={"Authorization": "Bearer invalid"}
                ).status_code,
                401,
            )
            check("still forwarded", pair(ins), "AA")
        status["A"] = 0
        check("offline TCP", (probe(ins), current(g)), ("-", "A"))
        status["A"] = 204
        check("online", pair(ins), "AA")
        if "--reload-comparison" in sys.argv:
            with tunnel(ins) as old:
                check("before reload", ping(old), "A")
                reload_provider(c, dict(cfg, listeners=[b]))
                check(
                    "removed entry old, new, unaffected",
                    (ping(old), probe(ins), pair(b)),
                    ("A", "-", "BB"),
                )
            reload_provider(c, cfg)
            check("restored entry", pair(ins), "AA")
            changed = dict(
                cfg, proxies=[dict(cfg["proxies"][1], name="A"), cfg["proxies"][1]]
            )
            with tunnel(ins) as old:
                check("before parameter change", ping(old), "A")
                reload_provider(c, changed)
                check("parameter old/new", (ping(old), pair(ins)), ("A", "BB"))
            reload_provider(c, cfg)
        with tunnel(ins) as old:
            check("before exit", ping(old), "A")
            provider.close()
            check("provider down", (ping(old), probe(ins), current(g)), ("-", "-", "A"))
        with Server((HOST, a["port"]), Peer) as replacement:
            replacement.node = "D"
            serve(replacement)
            check("old port selection", current(g), "A")
            check("unsafe takeover counterexample", probe(ins), "D")
            replacement.shutdown()
        provider.enter_context(core("provider", cfg))
        check("provider back", pair(ins), "AA")


def restarts(entries, cfg):
    """Compare provider-only restart with ordered stop/start. No reload API."""
    a, b = entries.values()
    ins = listener("restart", "pick", udp=True)
    gateway_cfg = gateway(entries, [ins])
    changed = dict(cfg, proxies=[dict(cfg["proxies"][1], name="A"), cfg["proxies"][1]])
    with contextlib.ExitStack() as stack:
        provider = stack.enter_context(contextlib.ExitStack())
        provider.enter_context(core("provider", cfg))
        g = stack.enter_context(core("restartG", gateway_cfg))
        with tunnel(ins) as old, tunnel(b) as old_b:
            ctrl, u = udp_session(ins)
            with ctrl, u:
                check(
                    "before restart",
                    (ping(old), ping(old_b), datagram(u)),
                    ("A", "B", "A"),
                )
                provider.close()
                check(
                    "during restart",
                    (ping(old), ping(old_b), datagram(u), probe(ins)),
                    ("-", "-", "-", "-"),
                )
                provider.enter_context(core("provider", changed))
                check(
                    "changed node", (current(g), pair(ins), pair(b)), ("A", "BB", "BB")
                )
                print("original UDP after restart", datagram(u))
                check(
                    "clear stale sessions",
                    api(g, "connections", method="DELETE").status_code,
                    204,
                )
                time.sleep(0.2)
                check("same UDP after cleanup", datagram(u), "B")
        with tunnel(ins) as old:
            check("before removal", ping(old), "B")
            provider.close()
            provider.enter_context(
                core("provider", dict(cfg, listeners=[b], proxies=cfg["proxies"][1:]))
            )
            check(
                "removed old/new and retained B",
                (ping(old), probe(ins), pair(b)),
                ("-", "-", "BB"),
            )
        provider.close()
        with Server((HOST, a["port"]), Peer) as replacement:
            replacement.node = "D"
            serve(replacement)
            with core("busy", cfg) as c:
                check("restart conflict API", api(c, "version").status_code, 200)
                check(
                    "stale gateway counterexample", (current(g), probe(ins)), ("A", "D")
                )
            replacement.shutdown()
        provider.enter_context(core("provider", cfg))
        check("restart recovered", pair(ins), "AA")

    with core("provider", cfg), core("restartG", gateway_cfg), tunnel(ins) as old:
        check("ordered before", ping(old), "A")
    with Server((HOST, a["port"]), Peer) as replacement:
        replacement.node = "D"
        serve(replacement)
        with core("busy", cfg) as c:
            check(
                "unready mapping", (api(c, "version").status_code, probe(a)), (200, "D")
            )
            check("ordered gateway remains off", probe(ins), "-")
        replacement.shutdown()
    with core("provider", cfg):
        if (pair(a), pair(b)) != ("AA", "BB"):
            raise RuntimeError("unexpected mapping")
        with core("restartG", gateway_cfg):
            check("ordered restored", pair(ins), "AA")


def multi():
    global tls, hits, status, delay, dnsport
    dnsport = port()
    cert, key = root / "cert.pem", root / "key.pem"
    subprocess.run(
        [
            "openssl",
            "req",
            "-x509",
            "-newkey",
            "rsa:2048",
            "-nodes",
            "-days",
            "1",
            "-subj",
            "/CN=127.0.0.1",
            "-addext",
            "subjectAltName=IP:127.0.0.1",
            "-keyout",
            key,
            "-out",
            cert,
        ],
        check=True,
        capture_output=True,
    )
    os.environ["SSL_CERT_FILE"] = str(cert)
    tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    tls.load_cert_chain(cert, key)
    hits, status, delay = [dict.fromkeys("ABCD", v) for v in (0, 204, 0)]
    with contextlib.ExitStack() as stack:
        proxies = []
        entries = {}
        for name in "AB":
            peer = stack.enter_context(Server((HOST, 0), Peer))
            peer.node = name
            proxies.append(node(name, serve(peer)))
            entries[name] = listener("in" + name, name, "socks", udp=True)
        cfg = config(proxies=proxies, listeners=list(entries.values()))
        with core("provider", cfg) as c:
            fixed(c, entries)
            sources()
            shared(entries)
        if "--skip-faults" not in sys.argv:
            faults(entries, cfg)
            restarts(entries, cfg)


def run(tmp):
    global root, echo, https_port
    if socket.if_nameindex() != [(1, "lo")]:
        raise SystemExit("Use isolated network namespace")
    root = Path(tmp)
    print(subprocess.check_output([BIN, "-v"], text=True).strip())
    echo = serve(Server((HOST, 0), Echo))
    serve(socketserver.ThreadingUDPServer((HOST, echo), Datagram))
    https_port = port()
    if "--skip-direct" not in sys.argv:
        direct()
    multi()
    if failures:
        raise SystemExit(str(failures))


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as tmp:
        run(tmp)
