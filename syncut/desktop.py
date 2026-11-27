"""The desktop app: the local server shown in a native window (WebView2 via pywebview)."""
from __future__ import annotations

import json
import threading

from . import __version__
from .server import make_server

TITLE = 'Nihad SyncCut'


def run() -> int:
    import webview

    window = None

    def picker(kind: str) -> str:
        if window is None:
            return ''
        if kind == 'folder':
            choice = window.create_file_dialog(webview.FileDialog.FOLDER)
        elif kind == 'setup':
            choice = window.create_file_dialog(webview.FileDialog.OPEN, file_types=('SyncCut setup (*.json)',))
        else:
            choice = window.create_file_dialog(webview.FileDialog.OPEN)
        return choice[0] if choice else ''

    server, url, job = make_server(picker=picker, desktop=True)
    threading.Thread(target=server.serve_forever, daemon=True).start()

    def on_drop(event):
        """Dropped folders arrive with their full path only on the Python side."""
        files = (event.get('dataTransfer') or {}).get('files') or []
        paths = [f.get('pywebviewFullPath') for f in files if f.get('pywebviewFullPath')]
        if paths:
            window.evaluate_js(f'window.syncut && window.syncut.dropped({json.dumps(paths[0])})')

    def on_loaded():
        from webview.dom import DOMEventHandler
        window.dom.document.events.drop += DOMEventHandler(on_drop, True, True)

    def on_closing():
        if job.busy:  # a running job is cancelled rather than abandoned
            job.cancelled = True
            job.event.set()
        return True

    window = webview.create_window(f'{TITLE} {__version__}', url, width=1280, height=840, min_size=(900, 640),
                                   background_color='#101114', text_select=True)
    window.events.loaded += on_loaded
    window.events.closing += on_closing
    webview.start(private_mode=False, storage_path=None)
    server.shutdown()
    return 0
