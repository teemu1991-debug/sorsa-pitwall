"""Testikäyttöön: Firebase RTDB:n REST + SSE -minitoteutus muistissa (GET/PUT/PATCH/DELETE, EventSource-striimit).
Käyttö: python3 fakedb.py [portti] [seed.json]   ·   /__dump palauttaa koko puun, /__reset tyhjentää."""
import json, sys, threading, queue, time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse, parse_qs
ROOT = {}; LOCK = threading.Lock(); LISTENERS = []  # (parts, queue)
def parts_of(p): return [x for x in p.strip('/').split('/') if x]
def get_at(parts):
    o = ROOT
    for k in parts:
        if not isinstance(o, dict) or k not in o: return None
        o = o[k]
    return o
def prune(o):
    if isinstance(o, dict):
        for k in list(o):
            o[k] = prune(o[k])
            if o[k] is None or o[k] == {}: del o[k]
        return o
    return o
def set_at(parts, v):
    global ROOT
    if not parts: ROOT = v if isinstance(v, dict) else {}; return
    o = ROOT
    for k in parts[:-1]:
        if not isinstance(o.get(k), dict): o[k] = {}
        o = o[k]
    if v is None: o.pop(parts[-1], None)
    else: o[parts[-1]] = v
    prune(ROOT)
def notify(parts, typ, data):
    for lp, q in list(LISTENERS):
        n = len(lp)
        if parts[:n] == lp:   # kirjoitus kuunnellun polun alle
            q.put((typ, '/' + '/'.join(parts[n:]), data))
        elif lp[:len(parts)] == parts:   # kirjoitus yläpuolelle: koko kuunneltu puu uudelleen
            q.put(('put', '/', get_at(lp)))
class H(BaseHTTPRequestHandler):
    protocol_version = 'HTTP/1.1'
    def cors(self):
        self.send_header('Access-Control-Allow-Origin', '*'); self.send_header('Access-Control-Allow-Methods', 'GET,PUT,PATCH,DELETE,POST,OPTIONS'); self.send_header('Access-Control-Allow-Headers', '*')
    def body(self, code, obj):
        b = json.dumps(obj).encode(); self.send_response(code); self.cors(); self.send_header('Content-Type', 'application/json'); self.send_header('Content-Length', str(len(b))); self.end_headers(); self.wfile.write(b)
    def do_OPTIONS(self): self.send_response(204); self.cors(); self.send_header('Content-Length', '0'); self.end_headers()
    def path_parts(self):
        u = urlparse(self.path); p = u.path
        if p.endswith('.json'): p = p[:-5]
        return parts_of(p), parse_qs(u.query)
    def do_GET(self):
        u = urlparse(self.path)
        if u.path == '/__dump':
            with LOCK: return self.body(200, ROOT)
        if u.path == '/__reset':
            with LOCK: set_at([], {}); return self.body(200, {})
        parts, qs = self.path_parts()
        if 'text/event-stream' in (self.headers.get('Accept') or ''):
            q = queue.Queue()
            with LOCK: init = get_at(parts); LISTENERS.append((parts, q))
            self.send_response(200); self.cors(); self.send_header('Content-Type', 'text/event-stream'); self.send_header('Cache-Control', 'no-cache'); self.end_headers()
            try:
                self.wfile.write(('event: put\ndata: ' + json.dumps({'path': '/', 'data': init}) + '\n\n').encode()); self.wfile.flush()
                while True:
                    try: typ, path, data = q.get(timeout=10)
                    except queue.Empty: self.wfile.write(b'event: keep-alive\ndata: null\n\n'); self.wfile.flush(); continue
                    self.wfile.write(('event: %s\ndata: %s\n\n' % (typ, json.dumps({'path': path, 'data': data}))).encode()); self.wfile.flush()
            except Exception: pass
            finally:
                with LOCK:
                    LISTENERS[:] = [x for x in LISTENERS if x[1] is not q]
            return
        with LOCK: v = get_at(parts)
        if qs.get('shallow') and isinstance(v, dict): v = {k: True for k in v}
        self.body(200, v)
    def read(self):
        n = int(self.headers.get('Content-Length') or 0); return json.loads(self.rfile.read(n) or b'null')
    def do_PUT(self):
        parts, _ = self.path_parts(); v = self.read()
        with LOCK: set_at(parts, v); notify(parts, 'put', v)
        self.body(200, v)
    def do_PATCH(self):
        parts, _ = self.path_parts(); v = self.read() or {}
        with LOCK:
            for k, x in v.items(): set_at(parts + parts_of(k), x)
            notify(parts, 'patch', v)
        self.body(200, v)
    def do_DELETE(self):
        parts, _ = self.path_parts()
        with LOCK: set_at(parts, None); notify(parts, 'put', None)
        self.body(200, None)
    def log_message(self, *a): pass
if __name__ == '__main__':
    port = int(sys.argv[1]) if len(sys.argv) > 1 else 8899
    if len(sys.argv) > 2: ROOT.update(json.load(open(sys.argv[2])))
    ThreadingHTTPServer.daemon_threads = True
    print('fakedb', port, flush=True); ThreadingHTTPServer(('127.0.0.1', port), H).serve_forever()
