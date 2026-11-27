"""Private loopback HTTP server for the interface. No remote services, no uploads.

Every URL carries a random token and requests must come from 127.0.0.1 with the
matching Host/Origin, so other local pages cannot drive the app.
"""
from __future__ import annotations

import contextlib
import json
import os
import secrets
import subprocess
import sys
import threading
import time
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from .engine import build
from .export_resolve import create_project
from .media import NO_WINDOW

HERE = Path(__file__).resolve().parent
UI = HERE / 'ui'
GUIDE = HERE.parent / 'Guide.html'
STATIC = {'': 'index.html', 'index.html': 'index.html', 'styles.css': 'styles.css', 'interface.js': 'interface.js'}
MIME = {'.html': 'text/html; charset=utf-8', '.css': 'text/css; charset=utf-8',
        '.js': 'text/javascript; charset=utf-8', '.json': 'application/json; charset=utf-8'}
IDLE_SHUTDOWN = 300  # seconds without a request while idle


class Job:
    """State shared between the HTTP handler and the worker thread."""

    def __init__(self):
        self.lock = threading.RLock()
        self.event = threading.Event()
        self.cancelled = False
        self.choices: dict = {}
        self.samples: dict = {}
        self.result = None
        self.busy = False
        self.last = time.monotonic()
        self.state: dict = {'phase': 'idle', 'log': []}

    def log(self, line):
        with self.lock:
            self.state['log'] = (self.state.get('log', []) + [str(line)])[-14:]

    def progress(self, stage, current, total, file):
        with self.lock:
            self.state['progress'] = {'stage': stage, 'current': current, 'total': total, 'file': file}

    def check(self):
        if self.cancelled:
            raise InterruptedError('Job cancelled')

    def review(self, clips, names):
        """Block the worker until the user assigns voices (or cancels)."""
        self.event.clear()
        self.check()
        with self.lock:
            self.samples = {str(c['id']): c['file'] for c in clips}
            self.choices = {}
            self.state.update(phase='voices', voices=[{k: v for k, v in c.items() if k != 'file'} for c in clips],
                              speakers=names)
        while not self.event.wait(0.5):
            self.check()
        self.check()
        with self.lock:
            self.samples = {}
            self.state['phase'] = 'running'
            return dict(self.choices)

    def start(self, cfg):
        with self.lock:
            if self.busy:
                raise ValueError('A job is already running.')
            self.result = None
            self.busy = True
            self.cancelled = False
            self.state = {'phase': 'running', 'log': []}

        def task():
            try:
                value = build(cfg, self.log, self.review, self.check, self.progress)
                with self.lock:
                    self.result = value
                    self.state.update(phase='done', result=value)
            except Exception as error:
                with self.lock:
                    self.state.update(phase='cancelled' if isinstance(error, InterruptedError) else 'error',
                                      error=str(error))
            finally:
                with self.lock:
                    self.busy = False
                    self.samples = {}
                    self.last = time.monotonic()

        threading.Thread(target=task, daemon=True).start()


def pick(kind: str) -> str:
    """Show a native file/folder picker (runs in a child process: Tk needs its own main thread)."""
    import tkinter as tk
    from tkinter import filedialog
    root = tk.Tk()
    root.withdraw()
    root.attributes('-topmost', True)
    try:
        if kind in ('folder', 'tree'):
            return filedialog.askdirectory(parent=root, mustexist=True) or ''
        if kind == 'setup':
            return filedialog.askopenfilename(parent=root, filetypes=[('SyncCut setup', '*.json')]) or ''
        return filedialog.askopenfilename(parent=root) or ''
    finally:
        root.destroy()


def _browse(kind: str, lock: threading.Lock) -> dict:
    if kind not in ('folder', 'tree', 'file', 'setup'):
        raise ValueError('Unknown picker')
    with lock:
        child = subprocess.run([sys.executable, '-m', 'syncut', '--pick', kind], cwd=str(HERE.parent),
                               stdout=subprocess.PIPE, stderr=subprocess.PIPE, creationflags=NO_WINDOW)
    if child.returncode:
        raise ValueError('The Windows picker could not open. Paste the full path in the field.')
    path = json.loads(child.stdout)
    result = {'path': path}
    if path and kind == 'tree':
        result['folders'] = [{'name': d.name, 'path': str(d)} for d in sorted(Path(path).iterdir())
                             if d.is_dir() and not d.name.startswith('.')]
    if path and kind == 'setup':
        cfg = json.loads(Path(path).read_text(encoding='utf-8-sig'))
        if not isinstance(cfg, dict) or not (cfg.get('media_root') or 'sources' in cfg):
            raise ValueError('Select a SyncCut Setup.json file.')
        result['config'] = cfg
    return result


def serve(auto_open=True, announce=False):
    job = Job()
    token = secrets.token_urlsafe(24)
    prefix = '/' + token + '/'
    picker_lock = threading.Lock()

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def reply(self, code, body, mime='application/json; charset=utf-8', download=None):
            if not isinstance(body, bytes):
                body = json.dumps(body, ensure_ascii=False).encode('utf8')
            self.send_response(code)
            for key, value in (('Content-Type', mime), ('Content-Length', str(len(body))),
                               ('Cache-Control', 'no-store'), ('X-Content-Type-Options', 'nosniff'),
                               ('Referrer-Policy', 'no-referrer'), ('X-Frame-Options', 'DENY')):
                self.send_header(key, value)
            if download:
                self.send_header('Content-Disposition', f'attachment; filename="{download}"')
            self.end_headers()
            with contextlib.suppress(ConnectionResetError, BrokenPipeError):
                self.wfile.write(body)

        def route(self):
            if self.headers.get('Host', '') != f'127.0.0.1:{self.server.server_port}' or not self.path.startswith(prefix):
                return None
            return self.path[len(prefix):].split('?', 1)[0]

        def do_GET(self):
            route = self.route()
            if route is None:
                return self.reply(404, {})
            job.last = time.monotonic()
            if route in STATIC:
                path = UI / STATIC[route]
                return self.reply(200, path.read_bytes(), MIME[path.suffix])
            if route == 'state':
                with job.lock:
                    return self.reply(200, job.state)
            if route == 'report':
                with job.lock:
                    result = job.result
                if result:
                    path = Path(result['dir']) / 'Sync_Report.csv'
                    if path.is_file():
                        return self.reply(200, path.read_bytes(), 'text/csv; charset=utf-8', path.name)
            if route.startswith('audio/'):
                with job.lock:
                    sample = job.samples.get(route[6:])
                data = Path(sample).read_bytes() if sample and Path(sample).is_file() else None
                if data:
                    return self.reply(200, data, 'audio/wav')
            if route == 'guide' and GUIDE.is_file():
                return self.reply(200, GUIDE.read_bytes(), MIME['.html'])
            return self.reply(404, {})

        def do_POST(self):
            route = self.route()
            origin = self.headers.get('Origin')
            if (route is None or (origin and origin != f'http://127.0.0.1:{self.server.server_port}')
                    or self.headers.get('X-SyncCut') != '1'):
                return self.reply(403, {})
            try:
                size = int(self.headers.get('Content-Length', '0'))
                if not 0 < size <= 2_000_000:
                    raise ValueError('Invalid request size')
                data = json.loads(self.rfile.read(size))
                job.last = time.monotonic()
                result = {}
                if route == 'run':
                    job.start(data)
                elif route == 'voices':
                    with job.lock:
                        if job.state.get('phase') != 'voices':
                            raise ValueError('No pending voice review')
                        job.choices = dict(data.get('mapping', {}))
                        job.event.set()
                elif route == 'cancel':
                    job.cancelled = True
                    job.event.set()
                elif route == 'browse':
                    result = _browse(data.get('kind'), picker_lock)
                elif route in ('open', 'resolve'):
                    if not job.result:
                        raise ValueError('No completed job')
                    if route == 'open':
                        os.startfile(job.result['dir'])
                    else:
                        with picker_lock:
                            result = create_project(job.result['dir'])
                elif route == 'exit':
                    if job.busy:
                        raise ValueError('Finish or cancel the job first.')
                    threading.Thread(target=self.server.shutdown, daemon=True).start()
                else:
                    return self.reply(404, {})
                return self.reply(200, result)
            except Exception as error:
                return self.reply(400, {'error': str(error)})

    server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
    url = f'http://127.0.0.1:{server.server_port}{prefix}'
    if announce:
        print(url, flush=True)
    if auto_open:
        webbrowser.open(url)

    def idle_watch():
        while True:
            time.sleep(20)
            if not job.busy and time.monotonic() - job.last > IDLE_SHUTDOWN:
                server.shutdown()
                return

    threading.Thread(target=idle_watch, daemon=True).start()
    try:
        server.serve_forever()
    finally:
        server.server_close()
