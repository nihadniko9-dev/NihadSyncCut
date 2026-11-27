"""Command line entry: `python -m syncut [--browser | --headless | --background Setup.json | --check]`."""
from __future__ import annotations

import argparse
import json
import sys
import tempfile
from pathlib import Path


def background(setup: str) -> int:
    """Run a saved Setup.json without the interface, logging next to the results."""
    from .engine import build
    cfg = json.loads(Path(setup).read_text(encoding='utf-8-sig'))
    directory = Path(cfg['out']) if cfg.get('out') else Path(setup).resolve().parent
    if not directory.is_dir():
        directory = Path(setup).resolve().parent
    with tempfile.NamedTemporaryFile(prefix='SyncCut-', suffix='.log', dir=directory, mode='w',
                                     encoding='utf-8', delete=False) as log:
        def note(message):
            log.write(str(message) + '\n')
            log.flush()

        def needs_review(samples, names):
            note('Mixed speakers need a first listening pass in the app. '
                 'Using wide/available coverage and review markers.')
            return {}

        def progress(stage, current, total, file):
            note(f'{stage} {current}/{total} · {file}' if total else stage)

        try:
            result = build(cfg, note, needs_review, progress=progress)
            note('Completed: ' + result['dir'])
            return 0
        except Exception as error:
            note('ERROR: ' + str(error))
            return 1


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog='syncut', description='Nihad SyncCut')
    parser.add_argument('--pick', choices=['folder', 'file', 'setup'], help=argparse.SUPPRESS)
    parser.add_argument('--browser', action='store_true', help='use the web browser instead of the app window')
    parser.add_argument('--headless', action='store_true', help='serve without opening anything; print the URL')
    parser.add_argument('--check', action='store_true', help='print located tools and exit')
    parser.add_argument('--background', metavar='SETUP_JSON', help='run a saved setup without the interface')
    args = parser.parse_args(argv)

    if args.pick:
        from .server import pick
        print(json.dumps(pick(args.pick), ensure_ascii=True))
        return 0
    if args.background:
        return background(args.background)
    if args.check:
        from .media import locate_tools
        print(json.dumps({'media': locate_tools(), 'runtime': sys.executable}))
        return 0
    if not (args.browser or args.headless):
        try:
            from .desktop import run
            return run()
        except ImportError:
            pass  # no pywebview/WebView2: fall back to the browser
    from .server import serve
    serve(not args.headless, args.headless)
    return 0


if __name__ == '__main__':
    sys.exit(main())
