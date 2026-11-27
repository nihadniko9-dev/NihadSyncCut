# Nihad SyncCut

Sync multi-camera shoots by their audio and build editable timelines for
Premiere Pro and DaVinci Resolve. Everything runs locally; original media is
referenced in place and never re-encoded.

> Work in progress: 1.1 is being rebuilt (new interface in Badini Kurdish and
> English, single-file Windows app, faster and more accurate sync).

## Development

```powershell
python -m venv .venv
.\.venv\Scripts\python -m pip install -e .[dev]
.\.venv\Scripts\python -m pytest
.\.venv\Scripts\python -m syncut            # app window
.\.venv\Scripts\python -m syncut --browser  # same interface in the browser
```

FFmpeg and FFprobe must be on `PATH` or in a `bin` folder next to the project.

## Layout

| Path | Purpose |
|---|---|
| `syncut/discover.py` | Find media and infer camera / mic / recorder roles |
| `syncut/media.py` | Probe metadata, decode analysis audio |
| `syncut/sync.py` | Audio fingerprint matching and placement on one clock |
| `syncut/speech.py` | Speech detection, mic levels, voice grouping |
| `syncut/timeline.py` | Master sync, programme and podcast timelines |
| `syncut/export_fcp7.py` | FCP7 XML for Premiere and Resolve |
| `syncut/export_resolve.py` | Build a Resolve project through its scripting API |
| `syncut/engine.py` | The full job pipeline |
| `syncut/survey.py` | Quick folder scan: sources, roles, thumbnails |
| `syncut/server.py`, `syncut/desktop.py` | Local server and the app window (WebView2) |
| `syncut/ui/` | Interface; text in `ui/i18n/ku.json` (Badini) and `en.json` |
| `syncut/store.py` | Language setting and recent projects (%APPDATA%) |
| `PremierePanel/` | UXP panel for Premiere Pro 25.6+ |
| `tests/` | Unit and end-to-end tests with synthetic shoots |
