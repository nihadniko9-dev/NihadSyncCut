"""Private loopback HTTP server for the interface. No remote services, no uploads.

Every URL carries a random token and requests must come from 127.0.0.1 with the
matching Host/Origin, so other local pages cannot drive the app. The same server
backs the desktop window (desktop.py) and the browser fallback.
"""
from __future__ import annotations

import contextlib
import json
import os
import secrets
import subprocess
import sys
import tempfile
import threading
import time
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from . import __version__, store
from .engine import build
from .export_resolve import create_project
from .media import NO_WINDOW
from .survey import survey, thumbnail_file

HERE = Path(__file__).resolve().parent
UI = HERE / 'ui'
GUIDE = HERE.parent / 'Guide.html'
MIME = {'.html': 'text/html; charset=utf-8', '.css': 'text/css; charset=utf-8',
        '.js': 'text/javascript; charset=utf-8', '.json': 'application/json; charset=utf-8',
        '.svg': 'image/svg+xml', '.png': 'image/png', '.ico': 'image/x-icon'}
IDLE_SHUTDOWN = 300  # seconds without a request while idle (browser mode only)


class Job:
    """State shared between the HTTP handler and the worker thread."""

    def __init__(self):
        self.lock = threading.RLock()
        self.event = threading.Event()
        self.cancelled = False
        self.choices: dict = {}
        self.samples: dict = {}
        self.result = None
        self.cfg = None
        self.busy = False
        self.started = 0.0
        self.last = time.monotonic()
        self.state: dict = {'phase': 'idle', 'log': []}

    def log(self, line):
        with self.lock:
            self.state['log'] = (self.state.get('log', []) + [str(line)])[-14:]

    def progress(self, stage, current, total, file):
        with self.lock:
            self.state['progress'] = {'stage': stage, 'current': current, 'total': total, 'file': file,
                                      'elapsed': round(time.monotonic() - self.started, 1)}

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
            self.cfg = cfg
            self.busy = True
            self.cancelled = False
            self.started = time.monotonic()
            self.state = {'phase': 'running', 'log': []}

        def task():
            try:
                value = build(cfg, self.log, self.review, self.check, self.progress)
                value['seconds'] = round(time.monotonic() - self.started)
                with contextlib.suppress(OSError, ValueError):
                    store.remember(cfg, value)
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
    """Native file/folder picker with Tk (runs in a child process: Tk needs its own main thread)."""
    import tkinter as tk
    from tkinter import filedialog
    root = tk.Tk()
    root.withdraw()
    root.attributes('-topmost', True)
    try:
        if kind == 'folder':
            return filedialog.askdirectory(parent=root, mustexist=True) or ''
        if kind == 'setup':
            return filedialog.askopenfilename(parent=root, filetypes=[('SyncCut setup', '*.json')]) or ''
        return filedialog.askopenfilename(parent=root) or ''
    finally:
        root.destroy()


def self_command(*args) -> list[str]:
    """Run this program again: the EXE itself when packaged, `python -m syncut` otherwise."""
    if getattr(sys, 'frozen', False):
        return [sys.executable, *args]
    return [sys.executable, '-m', 'syncut', *args]


def tk_picker(kind: str) -> str:
    with tempfile.TemporaryDirectory(prefix='NihadSyncCut-pick-') as folder:
        answer = Path(folder) / 'path.json'
        child = subprocess.run(self_command('--pick', kind, '--out', str(answer)), cwd=str(HERE.parent),
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, creationflags=NO_WINDOW)
        if child.returncode or not answer.is_file():
            raise ValueError('The Windows picker could not open. Paste the full path in the field.')
        return json.loads(answer.read_text(encoding='utf-8'))


def _browse(kind: str, picker, lock: threading.Lock) -> dict:
    if kind not in ('folder', 'file', 'setup'):
        raise ValueError('Unknown picker')
    with lock:
        path = picker(kind) or ''
    result = {'path': path}
    if path and kind == 'setup':
        cfg = json.loads(Path(path).read_text(encoding='utf-8-sig'))
        if not isinstance(cfg, dict) or not (cfg.get('media_root') or 'sources' in cfg):
            raise ValueError('Select a SyncCut Setup.json file.')
        result['config'] = cfg
    return result


def make_server(picker=tk_picker, desktop=False):
    """Create the server. Returns (server, url, job); call server.serve_forever() to run it."""
    job = Job()
    token = secrets.token_urlsafe(24)
    prefix = '/' + token + '/'
    picker_lock = threading.Lock()
    resolve_lock = threading.Lock()

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def reply(self, code, body, mime='application/json; charset=utf-8', download=None, cache=False):
            if not isinstance(body, bytes):
                body = json.dumps(body, ensure_ascii=False).encode('utf8')
            self.send_response(code)
            for key, value in (('Content-Type', mime), ('Content-Length', str(len(body))),
                               ('Cache-Control', 'max-age=3600' if cache else 'no-store'),
                               ('X-Content-Type-Options', 'nosniff'), ('Referrer-Policy', 'no-referrer'),
                               ('X-Frame-Options', 'DENY')):
                self.send_header(key, value)
            if download:
                self.send_header('Content-Disposition', f'attachment; filename="{download}"')
            self.end_headers()
            with contextlib.suppress(ConnectionResetError, BrokenPipeError, ConnectionAbortedError):
                self.wfile.write(body)

        def route(self):
            if self.headers.get('Host', '') != f'127.0.0.1:{self.server.server_port}' or not self.path.startswith(prefix):
                return None
            return self.path[len(prefix):].split('?', 1)[0]

        def static(self, route):
            name = route or 'index.html'
            path = (UI / name).resolve()
            if path.is_relative_to(UI) and path.is_file() and path.suffix in MIME:
                return path
            return None

        def do_GET(self):
            route = self.route()
            if route is None:
                return self.reply(404, {})
            job.last = time.monotonic()
            if route == 'state':
                with job.lock:
                    return self.reply(200, job.state)
            if route == 'boot':
                return self.reply(200, {'version': __version__, 'settings': store.settings(), 'recent': store.recent(),
                                        'desktop': desktop})
            if route.startswith('thumb/'):
                path = thumbnail_file(route[6:].removesuffix('.jpg'))
                if path:
                    return self.reply(200, path.read_bytes(), 'image/jpeg', cache=True)
                return self.reply(404, {})
            if route == 'report':
                with job.lock:
                    result = job.result
                if result:
                    path = Path(result['dir']) / 'Sync_Report.csv'
                    if path.is_file():
                        return self.reply(200, path.read_bytes(), 'text/csv; charset=utf-8', path.name)
                return self.reply(404, {})
            if route.startswith('audio/'):
                with job.lock:
                    sample = job.samples.get(route[6:])
                if sample and Path(sample).is_file():
                    return self.reply(200, Path(sample).read_bytes(), 'audio/wav')
                return self.reply(404, {})
            if route == 'guide' and GUIDE.is_file():
                return self.reply(200, GUIDE.read_bytes(), MIME['.html'])
            path = self.static(route)
            if path:
                return self.reply(200, path.read_bytes(), MIME[path.suffix])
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
                if route == 'scan':
                    result = survey(str(data.get('media_root', '')).strip().strip('"'))
                elif route == 'run':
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
                    result = _browse(data.get('kind'), picker, picker_lock)
                elif route == 'settings':
                    result = store.save_settings(data)
                elif route in ('open', 'resolve'):
                    target = data.get('dir') or (job.result or {}).get('dir')
                    if not target or not Path(target).is_dir():
                        raise ValueError('No completed job')
                    if route == 'open':
                        os.startfile(target)
                    else:
                        with resolve_lock:
                            result = create_project(target)
                elif route == 'reset':
                    with job.lock:
                        if job.busy:
                            raise ValueError('Finish or cancel the job first.')
                        job.state = {'phase': 'idle', 'log': []}
                        job.result = None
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
    return server, url, job


def serve(auto_open=True, announce=None):
    """Browser mode: serve until idle for IDLE_SHUTDOWN seconds or until the page exits."""
    server, url, job = make_server()
    if announce:
        announce(url)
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
