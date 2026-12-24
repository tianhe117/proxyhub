"""Local black-box probes for spec/02. Run with an absolute path to mihomo."""
import base64
import contextlib
import os
from pathlib import Path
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

import requests
import yaml

BIN = str(Path(sys.argv[1]).resolve())
HOST = '127.0.0.1'
SECRET = secrets.token_hex()
SESSION = requests.Session()
SESSION.trust_env = False
SESSION.headers['Authorization'] = 'Bearer ' + SECRET
failures = []


def check(label, actual, want):
    print('OK' if actual == want else 'FAIL', label, repr(actual), flush=True)
    if actual != want:
        failures.append((label, actual, want))


def tcp(port):
    return socket.create_connection((HOST, port), 2)


def pack(port):
    return b'\x01' + socket.inet_aton(HOST) + struct.pack('!H', port)


def read(s, n):
    data = b''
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
            self.request.settimeout(4)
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
        s.sendall(b'\x05\x00')
        cmd = read(s, 3)[1]
        kind = read(s, 1)[0]
        read(s, read(s, 1)[0] if kind == 3 else 4 if kind == 1 else 16)
        dest = int.from_bytes(read(s, 2), 'big')
        if cmd == 3:
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as u:
                u.bind((HOST, 0))
                u.settimeout(60)
                s.sendall(b'\x05\0\0' + pack(u.getsockname()[1]))
                while True:
                    data, addr = u.recvfrom(4096)
                    u.sendto(data[:-1] + node.encode(), addr)
        if dest == 4443:
            hits[node] += 1
        if status[node] == 0:
            s.sendall(b'\x05\x05\0' + pack(0))
            return
        s.sendall(b'\x05\0\0' + pack(0))
        if dest == 4443:
            with tls.wrap_socket(s, server_side=True) as conn:
                data = b''
                while b'\r\n\r\n' not in data:
                    data += read(conn, 1)
                time.sleep(delay[node])
                conn.sendall(f'HTTP/1.1 {status[node]} Test\r\nContent-Length: 0\r\nConnection: close\r\n\r\n'.encode())
        elif dest == echo:
            while read(s, 1):
                s.sendall(node.encode())


allocated = set()


def port():
    while True:
        with socket.socket() as s:
            s.bind((HOST, 0))
            value = s.getsockname()[1]
        if value not in allocated:
            allocated.add(value)
            return value


def listener(name, target='DIRECT', kind='mixed', **opts):
    return dict(name=name, type=kind, listen=HOST, port=port(), proxy=target, **opts)


def config(**kw):
    return {'allow-lan': False, 'log-level': 'info', 'ipv6': False,
            'rules': ['MATCH,REJECT'], 'profile': {'store-selected': False}, **kw}


def write(folder, cfg):
    d = root / folder
    d.mkdir(exist_ok=True)
    path = d / 'config.yaml'
    path.write_text(yaml.safe_dump(cfg, sort_keys=False))
    return [BIN, '-d', str(d), '-f', str(path)]


def api(ctrl, path, **kw):
    return SESSION.request('PUT' if 'json' in kw else kw.pop('method', 'GET'),
                           f'http://{HOST}:{ctrl}/'+path, timeout=3, **kw)


def wait(fn, seconds=5):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        try:
            if fn():
                return True
        except (OSError, requests.RequestException, KeyError):
            pass
        time.sleep(.08)
    return False


@contextlib.contextmanager
def core(folder, cfg):
    ctrl = port()
    cmd = write(folder, {**cfg, 'external-controller': f'{HOST}:{ctrl}', 'secret': SECRET})
    log = root / (folder + '.log')
    with log.open('w') as out:
        proc = subprocess.Popen(cmd, stdout=out, stderr=out)
        try:
            if not wait(lambda: proc.poll() is not None or api(ctrl, 'version').ok) or proc.poll() is not None:
                raise RuntimeError('startup failed')
            time.sleep(.15)
            yield ctrl
        except Exception:
            print(log.read_text()[-1600:])
            raise
        finally:
            proc.terminate()
            proc.wait(5)


def tunnel(li, mode='socks', password=None, udp=False):
    s = tcp(li['port'])
    try:
        if mode == 'http':
            token = base64.b64encode(f'u:{password}'.encode()).decode()
            s.sendall(f'CONNECT {HOST}:{echo} HTTP/1.1\r\nHost: {HOST}:{echo}\r\nProxy-Authorization: Basic {token}\r\n\r\n'.encode())
            data = b''
            while not data.endswith(b'\r\n\r\n'):
                data += read(s, 1)
            if b' 200 ' not in data:
                raise ValueError
        else:
            s.sendall(b'\x05\x02\0\x02')
            method = read(s, 2)[1]
            if method == 2:
                pw = password.encode()
                s.sendall(b'\x01\x01u' + bytes([len(pw)]) + pw)
                if read(s, 2)[1]:
                    raise ValueError
            elif method:
                raise ValueError
            s.sendall(bytes([5, 3 if udp else 1, 0])+pack(0 if udp else echo))
            reply = read(s, 10)
            if reply[1]:
                raise ValueError
            if udp:
                return s, int.from_bytes(reply[-2:], 'big')
        return s
    except Exception:
        s.close()
        raise


def ping(s):
    try:
        s.sendall(b'X')
        return read(s, 1).decode()
    except (OSError, EOFError):
        return '-'


def probe(*args):
    try:
        with tunnel(*args) as s:
            return ping(s)
    except (OSError, EOFError, ValueError):
        return '-'


def direct():
    inbound = [listener(t, kind=t, users=[dict(username='u', password=t)]) for t in ('http','socks','mixed')]
    cipher = 'aes-128-gcm'
    user = str(uuid.uuid4())
    inbound += [listener('ss-in',kind='shadowsocks',cipher=cipher,password=SECRET),
                listener('vm-in',kind='vmess',users=[dict(username='u',uuid=user,alterId=0)])]
    with core('direct', config(listeners=inbound)):
        for li in inbound[:3]:
            t = li['type']
            for mode in (('http','socks') if t == 'mixed' else (t,)):
                check(t+'/'+mode, [probe(li,mode,t),probe(li,mode,'other')], ['X','-'])
        clients, routes = [], []
        for bad in (False, True):
            for t, li, params in [('ss',inbound[3],dict(cipher=cipher,password='other' if bad else SECRET)),
                                  ('vmess',inbound[4],dict(uuid=str(uuid.uuid4()) if bad else user,alterId=0,cipher='auto'))]:
                name = t+str(int(bad))
                clients.append(dict(type=t,name=name,server=HOST,port=li['port'],**params))
                routes.append(listener('client'+name,name))
        with core('client', config(proxies=clients,listeners=routes)):
            check('SS/VMess valid then invalid', [probe(x) for x in routes], ['X','X','-','-'])
    with socket.socket() as occupied:
        occupied.bind((HOST,0))
        occupied.listen()
        li = listener('occupied')
        li['port'] = occupied.getsockname()[1]
        try:
            with core('busy',config(listeners=[li])) as c:
                check('occupied API',api(c,'version').status_code,200)
        except RuntimeError:
            check('occupied API', 'startup failed',200)
        check('occupied error', 'address already in use' in (root/'busy.log').read_text(), True)


def validation():
    good = dict(type='vmess',name='nested',server=HOST,port=12345,uuid=str(uuid.uuid4()),alterId=0,
                cipher='auto',network='ws',**{'ws-opts':{'path':'/demo','headers':{'Host':'example.invalid'}}})
    nodes = [good,dict(good,name='bad1',type='invalidkind'),dict(good,name='bad2',port='invalid')]
    for indexes in [[0],[0,1,2],[0,2],[0]]:
        ret = subprocess.run(write('cli',config(proxies=[nodes[i] for i in indexes]))+['-t'],
                             capture_output=True,text=True)
        check('CLI '+str(indexes),ret.returncode==0,len(indexes)==1)
        if ret.returncode:
            print((ret.stdout+ret.stderr)[-440:])


def udp_session(li):
    ctrl, relay = tunnel(li,udp=True)
    udp = socket.socket(socket.AF_INET,socket.SOCK_DGRAM)
    udp.settimeout(1)
    udp.connect((HOST,relay))
    return ctrl,udp


def datagram(u):
    try:
        u.send(b'\0\0\0'+pack(echo)+b'X')
        return u.recv(4096)[-1:].decode()
    except OSError:
        return '-'


def groups():
    global tls, hits, status, delay
    cert, key = root/'cert.pem',root/'key.pem'
    subprocess.run(['openssl','req','-x509','-newkey','rsa:2048','-nodes','-days','1','-subj','/CN=127.0.0.1',
                    '-addext','subjectAltName=IP:127.0.0.1','-keyout',key,'-out',cert],check=True,capture_output=True)
    os.environ['SSL_CERT_FILE'] = str(cert)
    tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    tls.load_cert_chain(cert,key)
    url = 'https://127.0.0.1:4443/check'
    hits, status, delay = {}, {}, {}
    proxies = []
    for name in 'ABCDEFG':
        server = Server((HOST,0),Peer)
        server.node = name
        hits[name],status[name],delay[name] = 0,204,.12 if name=='A' else .005
        proxies.append(dict(name=name,type='socks5',server=HOST,port=serve(server),udp=True))

    def auto(name,nodes,lazy=False):
        return dict(name=name,type='fallback',proxies=list(nodes),url=url,interval=1,timeout=700,
                    lazy=lazy,**{'expected-status':204})

    def manual(default):
        return dict(name='manual',type='select',proxies=['A','B','G'],**{'default-selected':default})

    def info(name):
        return api(c,'proxies/'+name).json()

    def now(name):
        return info(name)['now']

    def state(name):
        return info(name).get('extra',{}).get(url,{}).get('alive')

    def test(name,timeout=700):
        res = api(c,'proxies/'+name+'/delay',params=dict(url=url,timeout=timeout,expected='204'))
        print('delay',name,res.status_code,res.text.strip(),state(name))
        return res.status_code

    def switch():
        check('PUT',api(c,'proxies/manual',json={'name':'B'}).status_code,204)

    def failover(node,code,target):
        status[node]=code
        wait(lambda: state(node)==(code==204) and now('auto')==target)
        check(f'{node}={code}',(state(node),now('auto'),probe(a)),(code==204,target,target))

    m,m2,other,a,one,idle = [listener('in'+str(i),g,udp=True) for i,g in
                            enumerate(['manual','manual','other','auto','one','idle'])]
    groups_cfg = [manual('A'),dict(name='other',type='select',proxies=['A']),
                  auto('auto','ABC'),auto('one','D'),auto('idle','E',True)]
    cfg = config(proxies=proxies,listeners=[m,m2,other,a,one,idle],**{'proxy-groups':groups_cfg})
    with core('groups',cfg) as c:
        wait(lambda: all(state(x) for x in 'ABCD'),3)
        print('delays', {x:info(x).get('extra',{}).get(url,{}).get('history') for x in 'ABC'}, 'hits',hits)
        check('all healthy',[state(x) for x in 'ABCD'],[True]*4)
        check('priority',probe(a),'A')
        check('A slower than B',info('A')['extra'][url]['history'][-1]['delay'] > info('B')['extra'][url]['history'][-1]['delay'],True)
        initial = hits.copy()
        time.sleep(2.3)
        print('idle deltas',{x:hits[x]-initial[x] for x in hits})
        check('lazy idle/ungrouped',[hits[x]-initial[x] for x in 'EFG'],[0,0,0])
        check('nonlazy idle',hits['D']>initial['D'],True)
        check('idle use',probe(idle),'E')
        check('lazy resumed',wait(lambda:hits['E']>initial['E'],2),True)
        check('manual only test',test('G'),200)
        check('unassigned test',test('F'),200)
        status['F']=200
        check('wrong status still returns delay API 200',test('F'),200)
        check('wrong HTTP code',state('F'),False)
        status['F']=204
        delay['F']=.5
        check('timeout',test('F',100),504)
        delay['F']=.005
        check('single AUTO',probe(one),'D')
        status['D']=0
        wait(lambda:state('D') is False)
        check('single down',(state('D'),probe(one)),(False,'-'))
        status['D']=204
        wait(lambda:state('D') is True)
        check('single restored',probe(one),'D')
        status['A']=200
        test('A')
        check('shared manual test',(now('manual'),now('auto'),probe(a)),('A','B','B'))
        status['A']=204
        test('A')
        check('manual test recovery',now('auto'),'A')
        # Existing peer sessions remain usable when new TCP dials fail.
        with contextlib.ExitStack() as stack:
            def hold(li):
                t=stack.enter_context(tunnel(li))
                ctrl,u=udp_session(li)
                stack.enter_context(ctrl)
                stack.enter_context(u)
                return t,u
            def pair(pair):
                return ping(pair[0])+datagram(pair[1])
            old_m,old_a=hold(m),hold(a)
            check('old TCP/UDP',[pair(old_m),pair(old_a)],['AA','AA'])
            switch()
            check('manual shared',[probe(x) for x in [m,m2,other,a]],['B','B','A','A'])
            check('manual old/new',[pair(old_m),pair(hold(m))],['AA','BB'])
            failover('A',0,'B')
            old_b=hold(a)
            check('failover old/new',[pair(old_a),pair(old_b)],['AA','BB'])
            failover('B',0,'C')
            status['C']=0
            wait(lambda:state('C') is False)
            print('all down now', now('auto'))
            check('all down',([state(x) for x in 'ABC'],now('auto'),probe(a)),([False]*3,'A','-'))
            status['C']=204
            wait(lambda:state('C') is True)
            check('recover C',probe(a),'C')
            failover('B',204,'B')
            failover('A',204,'A')
            check('failback old/new',[pair(old_b),pair(hold(a))],['BB','AA'])
            def ids():
                return {x['id'] for x in (api(c,'connections').json()['connections'] or [])}
            before=ids()
            print('tracked',len(before))
            check('DELETE',api(c,'connections',method='DELETE').status_code,204)
            time.sleep(.15)
            check('old IDs gone',bool(before) and not (before & ids()),True)
            check('old tcp closed',[ping(old_m[0]),ping(old_b[0])],['-','-'])
            check('UDP after DELETE',[datagram(old_m[1]),datagram(old_b[1])],['B','A'])
            check('after close',(now('manual'),now('auto'),state('A'),pair(hold(m))),('B','A',True,'BB'))

    cfg['listeners']=[m]
    cfg['proxy-groups']=[manual('A')]
    with core('groups',cfg) as c:
        check('store off restart',now('manual'),'A')
    cfg['proxy-groups']=[manual('B')]
    with core('groups',cfg) as c:
        check('store off nonfirst default',now('manual'),'B')
    cfg['profile']['store-selected']=True
    cfg['proxy-groups']=[manual('A')]
    with core('groups',cfg) as c:
        switch()
        time.sleep(1.5)
    with core('groups',cfg) as c:
        check('store on restart with default A, cached B',now('manual'),'B')


def run():
    global root, echo
    root = Path(tmp)
    print(subprocess.check_output([BIN, '-v'], text=True).strip())
    echo = serve(Server((HOST,0), Echo))
    validation()
    direct()
    if '--basic' not in sys.argv:
        groups()
        print('Completed full suite')
    if failures:
        raise SystemExit(str(failures))


if __name__ == '__main__':
    with tempfile.TemporaryDirectory() as tmp:
        run()
