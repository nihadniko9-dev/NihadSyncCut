"""Command line entry: `python -m syncut [--browser | --headless | --background Setup.json | --check]`."""
from __future__ import annotations

import argparse
import json
import sys
import tempfile
from pathlib import Path


def background(setup: str) -> int:
    """Run a saved Setup.json without the interface, logging next to the results (or the setup)."""
    from .engine import build
    setup_path = Path(setup).resolve()
    try:
        cfg = json.loads(setup_path.read_text(encoding='utf-8-sig'))
        if not isinstance(cfg, dict):
            raise ValueError('not a SyncCut setup')
    except (OSError, ValueError) as error:
        cfg, problem = {}, f'ERROR: could not read {setup_path.name}: {error}'
    else:
        problem = ''
    directory = Path(cfg['out']) if cfg.get('out') else setup_path.parent
    if not directory.is_dir():
        directory = setup_path.parent
    with tempfile.NamedTemporaryFile(prefix='SyncCut-', suffix='.log', dir=directory, mode='w',
                                     encoding='utf-8', delete=False) as log:
        def note(message):
            print(message, file=log, flush=True)

        if problem:
            note(problem)
            return 1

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


def emit(text: str, target: str | None) -> None:
    """Hand a result back to the caller. A windowed EXE has no stdout, so it can write to a file."""
    if target:
        Path(target).write_text(text, encoding='utf-8')
    elif sys.stdout is not None:
        print(text, flush=True)
    else:
        (Path(tempfile.gettempdir()) / 'NihadSyncCut-output.txt').write_text(text, encoding='utf-8')


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog='NihadSyncCut', description='Nihad SyncCut')
    parser.add_argument('setup', nargs='?', help='a Setup.json to run without the interface (drag it onto the EXE)')
    parser.add_argument('--pick', choices=['folder', 'file', 'setup'], help=argparse.SUPPRESS)
    parser.add_argument('--out', metavar='FILE', help=argparse.SUPPRESS)
    parser.add_argument('--browser', action='store_true', help='use the web browser instead of the app window')
    parser.add_argument('--headless', action='store_true', help='serve without opening anything; print the URL')
    parser.add_argument('--check', action='store_true', help='print located tools and exit')
    parser.add_argument('--background', metavar='SETUP_JSON', help='run a saved setup without the interface')
    args = parser.parse_args(argv)

    if args.pick:
        from .server import pick
        emit(json.dumps(pick(args.pick), ensure_ascii=True), args.out)
        return 0
    background_setup = args.background or (args.setup if args.setup and args.setup.lower().endswith('.json') else None)
    if background_setup:
        return background(background_setup)
    if args.check:
        from .media import locate_tools
        emit(json.dumps({'media': locate_tools(), 'runtime': sys.executable}), args.out)
        return 0
    if not (args.browser or args.headless):
        try:
            from .desktop import run
            return run()
        except Exception:  # no pywebview or no WebView2 runtime: the browser still works
            pass
    from .server import serve
    serve(not args.headless, lambda url: emit(url, args.out) if args.headless else None)
    return 0


if __name__ == '__main__':
    sys.exit(main())
