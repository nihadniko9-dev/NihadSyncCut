"""Private loopback UI for the desktop launcher. No remote services or uploads."""
import argparse
import contextlib
import json
import os
from pathlib import Path
import secrets
import subprocess
import sys
import tempfile
import threading
import time
import webbrowser
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer

from engine import build
from media import locate_tools,HIDE
from resolve_import import create_project

HERE=Path(__file__).resolve().parent


class App:
    def __init__(self):
        self.lock=threading.RLock(); self.event=threading.Event(); self.cancelled=False; self.choices={}; self.samples={}; self.result=None; self.busy=False; self.last=time.monotonic(); self.state={'phase':'idle','log':[]}
    def log(self,line):
        with self.lock: self.state['log']=(self.state.get('log',[])+[str(line)])[-14:]
    def progress(self,stage,current,total,file):
        with self.lock:
            self.state['progress']={'stage':stage,'current':current,'total':total,'file':file}
    def check(self):
        if self.cancelled: raise InterruptedError('Job cancelled')
    def review(self,clips,names):
        self.event.clear(); self.check()
        with self.lock:
            self.samples={str(c['id']):c['file'] for c in clips}; self.choices={}; self.state.update(phase='voices',voices=[{k:v for k,v in c.items() if k!='file'} for c in clips],speakers=names)
        while not self.event.wait(.5): self.check()
        self.check()
        with self.lock: self.samples={}; self.state['phase']='running'; return dict(self.choices)
    def start(self,cfg):
        with self.lock:
            if self.busy: raise ValueError('A job is already running.')
            self.result=None; self.busy=True; self.cancelled=False; self.state={'phase':'running','log':[]}
        def task():
            try:
                value=build(cfg,self.log,self.review,self.check,self.progress)
                with self.lock: self.result=value; self.state.update(phase='done',result=value)
            except Exception as e:
                with self.lock: self.state.update(phase='cancelled' if isinstance(e,InterruptedError) else 'error',error=str(e))
            finally:
                with self.lock: self.busy=False; self.samples={}; self.last=time.monotonic()
        threading.Thread(target=task,daemon=True).start()


def dialog(kind):
    import tkinter as tk
    from tkinter import filedialog
    root=tk.Tk(); root.withdraw(); root.attributes('-topmost',True)
    try:
        if kind in ('folder','tree'): p=filedialog.askdirectory(parent=root,mustexist=True)
        elif kind=='setup': p=filedialog.askopenfilename(parent=root,filetypes=[('SyncCut setup','*.json')])
        else: p=filedialog.askopenfilename(parent=root)
        print(json.dumps(p or '',ensure_ascii=True))
    finally: root.destroy()


def serve(auto_open=True,announce=False):
    app=App(); token=secrets.token_urlsafe(24); prefix='/'+token+'/'; local=threading.Lock()
    class Handler(BaseHTTPRequestHandler):
        def log_message(self,*args): pass
        def reply(self,code,body,mime='application/json; charset=utf-8',download=None):
            if not isinstance(body,bytes): body=json.dumps(body,ensure_ascii=False).encode('utf8')
            self.send_response(code); self.send_header('Content-Type',mime); self.send_header('Content-Length',str(len(body))); self.send_header('Cache-Control','no-store'); self.send_header('X-Content-Type-Options','nosniff'); self.send_header('Referrer-Policy','no-referrer'); self.send_header('X-Frame-Options','DENY')
            if download: self.send_header('Content-Disposition',f'attachment; filename="{download}"')
            self.end_headers()
            with contextlib.suppress(ConnectionResetError,BrokenPipeError): self.wfile.write(body)
        def route(self):
            if self.headers.get('Host','')!=f'127.0.0.1:{self.server.server_port}' or not self.path.startswith(prefix): return None
            return self.path[len(prefix):].split('?',1)[0]
        def do_GET(self):
            route=self.route()
            if route is None: return self.reply(404,{})
            app.last=time.monotonic()
            if route in ('','index.html'): return self.reply(200,(HERE/'index.html').read_bytes(),'text/html; charset=utf-8')
            if route=='styles.css': return self.reply(200,(HERE/route).read_bytes(),'text/css; charset=utf-8')
            if route=='interface.js': return self.reply(200,(HERE/route).read_bytes(),'text/javascript; charset=utf-8')
            if route=='state':
                with app.lock: return self.reply(200,app.state)
            if route=='report':
                with app.lock: result=app.result
                if result:
                    name='Sync_Report.csv'
                    path=Path(result['dir'])/name
                    if path.is_file(): return self.reply(200,path.read_bytes(),'text/csv; charset=utf-8',name)
            if route.startswith('audio/'):
                with app.lock: p=app.samples.get(route[6:]); data=Path(p).read_bytes() if p and Path(p).is_file() else None
                if data: return self.reply(200,data,'audio/wav')
            if route=='guide': return self.reply(200,(HERE.parent/'Guide.html').read_bytes(),'text/html; charset=utf-8')
            return self.reply(404,{})
        def do_POST(self):
            route=self.route(); origin=self.headers.get('Origin'); valid=f'http://127.0.0.1:{self.server.server_port}'
            if route is None or (origin and origin!=valid) or self.headers.get('X-SyncCut')!='1': return self.reply(403,{})
            try:
                n=int(self.headers.get('Content-Length','0'))
                if not 0<n<=2_000_000: raise ValueError('Invalid request size')
                data=json.loads(self.rfile.read(n)); result={}; app.last=time.monotonic()
                if route=='run': app.start(data)
                elif route=='voices':
                    with app.lock:
                        if app.state.get('phase')!='voices': raise ValueError('No pending voice review')
                        app.choices=dict(data.get('mapping',{})); app.event.set()
                elif route=='cancel': app.cancelled=True; app.event.set()
                elif route=='browse':
                    kind=data.get('kind');
                    if kind not in ('folder','tree','file','setup'): raise ValueError('Unknown picker')
                    with local:
                        p=subprocess.run([sys.executable,str(HERE/'app.py'),'--pick',kind],stdout=subprocess.PIPE,stderr=subprocess.PIPE,creationflags=HIDE)
                    if p.returncode: raise ValueError('The Windows picker could not open. Paste the full path in the field.')
                    path=json.loads(p.stdout); result={'path':path}
                    if path and kind=='tree':
                        result['folders']=[{'name':d.name,'path':str(d)} for d in sorted(Path(path).iterdir()) if d.is_dir() and not d.name.startswith('.')]
                    if path and kind=='setup':
                        cfg=json.loads(Path(path).read_text(encoding='utf-8-sig'))
                        if not isinstance(cfg,dict) or not (cfg.get('media_root') or 'sources' in cfg): raise ValueError('Select a SyncCut Setup.json file.')
                        result['config']=cfg
                elif route in ('open','resolve'):
                    if not app.result: raise ValueError('No completed job')
                    if route=='open': os.startfile(app.result['dir'])
                    else:
                        with local: result=create_project(app.result['dir'])
                elif route=='exit':
                    if app.busy: raise ValueError('Finish or cancel the job first.')
                    threading.Thread(target=self.server.shutdown,daemon=True).start()
                else: return self.reply(404,{})
                return self.reply(200,result)
            except Exception as e: return self.reply(400,{'error':str(e)})
    server=ThreadingHTTPServer(('127.0.0.1',0),Handler); url=f'http://127.0.0.1:{server.server_port}{prefix}'
    if announce: print(url,flush=True)
    if auto_open: webbrowser.open(url)
    def idle():
        while True:
            time.sleep(20)
            if not app.busy and time.monotonic()-app.last>300: server.shutdown(); return
    threading.Thread(target=idle,daemon=True).start()
    try: server.serve_forever()
    finally: server.server_close()


def background(setup):
    cfg=json.loads(Path(setup).read_text(encoding='utf-8-sig'))
    directory=Path(cfg['out']) if cfg.get('out') else Path(setup).resolve().parent
    if not directory.is_dir(): directory=Path(setup).resolve().parent
    with tempfile.NamedTemporaryFile(prefix='SyncCut-',suffix='.log',dir=directory,mode='w',encoding='utf-8',delete=False) as log:
        def note(s): log.write(str(s)+'\n'); log.flush()
        def needs_review(samples,names):
            note('Mixed speakers need a first listening pass in the app. Using wide/available coverage and review markers.')
            return {}
        def progress(stage,current,total,file):
            note(f'{stage} {current}/{total} · {file}' if total else stage)
        try:
            result=build(cfg,note,needs_review,progress=progress); note('Completed: '+result['dir']); return 0
        except Exception as e: note('ERROR: '+str(e)); return 1


if __name__=='__main__':
    parser=argparse.ArgumentParser(); parser.add_argument('--pick',choices=['folder','tree','file','setup']); parser.add_argument('--headless',action='store_true'); parser.add_argument('--check',action='store_true'); parser.add_argument('--background',metavar='SETUP_JSON'); args=parser.parse_args()
    if args.pick: dialog(args.pick)
    elif args.background: sys.exit(background(args.background))
    elif args.check: print(json.dumps({'media':locate_tools(),'runtime':sys.executable}))
    else: serve(not args.headless,args.headless)
