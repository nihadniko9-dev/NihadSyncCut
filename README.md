<p align="center"><img src="packaging/icon.png" width="96" alt=""></p>

<h1 align="center">Nihad SyncCut</h1>

<p align="center">
Sync multi-camera shoots by their sound and get editable timelines for<br>
<b>Premiere Pro</b> and <b>DaVinci Resolve</b>. Runs on your PC; originals are never changed.<br>
<a href="#بادینی">بادینی</a> · <a href="../../releases/latest">Download</a>
</p>

<p align="center"><img src="docs/home-en.png" width="760" alt="Nihad SyncCut home screen in English"></p>

## What it does

- **Syncs every camera and recorder by audio**: no timecode or clapper needed,
  works when camera clocks are wrong. Picture lands within half a frame of the sound.
- **Corrects clock drift** between devices (measured, then fixed at every cut).
- **Builds timelines**: a master sync timeline with every recording, plus an edit:
  - **Podcast**: cuts to the close-up of whoever is talking. With each person's
    microphone on its own channel this is automatic; on one mixed track a local
    speaker-recognition model groups the voices and you name them by listening,
  - **Interview / programme**: keeps the speech, removes long silences,
  - **Sync only**.
- **Imports cleanly**: FCP7 XML for Premiere Pro (bins + timelines) and DaVinci
  Resolve, or a new Resolve project created directly.
- **Badini Kurdish and English** interface.
- **Local only**: nothing is uploaded; analysis files are temporary.

## Install

1. Download `NihadSyncCut-…-win64.zip` from [Releases](../../releases/latest).
2. Unzip it anywhere and run `NihadSyncCut\NihadSyncCut.exe`.

Windows 10 or 11 (64-bit). Nothing else to install: Python and FFmpeg are inside.
The app is not code-signed, so the first time Windows may say *"Windows protected
your PC"*: click **More info › Run anyway**.

## Use

1. **Choose the shoot folder** (or drag it onto the window). One folder per
   camera or recorder works best, e.g. `Cam 01`, `Cam 02`, `Sound`.
2. **Check your cameras**: each card shows a frame from that camera. Set its
   role (wide, close-up of a person, B-roll / behind the scenes, main sound,
   a person's microphone) and, for close-ups, who is in the shot.
3. **Sync and build**. For podcasts recorded on one mixed track, SyncCut plays
   short voice samples and asks who is who.
4. **Open the results**: in Premiere, *File › Import* `Premiere_Project.xml`;
   in Resolve, use *New DaVinci Resolve project* or *File › Import › Timeline*.

Results go to `SyncCut Results` inside the shoot folder: `01_Master_Sync.xml`,
`02_Editable_Cut.xml`, `Premiere_Project.xml`, `Sync_Report.csv` (how each file
was placed) and `Setup.json` (drag it onto the EXE to run the same job again
without the interface).

**Tip for podcasts:** record each person's lav on its own channel (for example
a DJI Mic in split/stereo mode into the wide camera: host on CH1, guest on CH2)
and tick *Each channel is a different person's microphone*. Angle switching is
then automatic and accurate.

---

<div dir="rtl" align="right">

## بادینی

**Nihad SyncCut** کامێرا و مایکێن وێنەگرتنێ ب دەنگێ وان سینک دکەت و تایملاینێن ئامادە بۆ
**Premiere Pro** و **DaVinci Resolve** چێدکەت. ل سەر کۆمپیوتەرێ تە کار دکەت و فایلێن ئەسلی ناگوهۆڕیت.

<img src="docs/home-ku.png" width="760" alt="Nihad SyncCut ب بادینی">

### چ دکەت
- هەمی کامێرا و ڕیکۆردەران ب دەنگی سینک دکەت، پێدڤی ب تایمکۆد یان کلاپێری نینە، و دەمێ دەمژمێرێن کامێرایان خەلەت بن ژی کار دکەت.
- جیاوازیا دەمژمێرێ دناڤبەرا ئامیران دا دپێڤیت و ل هەر بڕینەکێ چاک دکەت.
- تایملاینا سینکێ و مۆنتاژەکێ چێدکەت: **پۆدکاست** (دچیتە سەر وی کەسێ دئاخڤیت)، **هەڤپەیڤین / بەرنامە** (ئاخڤتنێ دهێلیت و بێدەنگیێن درێژ ژێ دبەت) یان **تنێ سینک**.
- ڕووکار ب **بادینی** و **ئینگلیزی** یە.

### دامەزراندن
فایلا `NihadSyncCut-…-win64.zip` ژ [Releases](../../releases/latest) داگرە، ڤەکە و `NihadSyncCut.exe` ڤەکە.
چ تشتێن دی پێدڤی نینن.

### بکارئینان
١. فۆلدەرێ وێنەگرتنێ هەلبژێرە یان بکێشە سەر پەنجەرێ.
٢. کامێرایێن خۆ بپشکنە: ئەرکێ هەر ئێکێ و ناڤێ کەسێ د وێنەی دا دیار بکە.
٣. «سینک بکە و تایملاینان چێبکە» بکە.
٤. ل Premiere: ‏File › Import و `Premiere_Project.xml`. ل Resolve: دوگمەیا «پرۆژەیەکا نوی ل DaVinci Resolve».

**شیرەتەک بۆ پۆدکاستێ:** مایکا هەر کەسەکی ل سەر کەنالەکێ جودا تۆمار بکە (بۆ نموونە پێشکێشکار ل CH1 و میڤان ل CH2)، دا گوهۆڕینا کامێرایان خۆکار و دروست بیت.

</div>

---

## Development

```powershell
python -m venv .venv
.\.venv\Scripts\python -m pip install -e .[dev]
.\.venv\Scripts\python -m pytest
.\.venv\Scripts\python -m syncut            # app window
.\.venv\Scripts\python -m syncut --browser  # same interface in the browser
```

FFmpeg and FFprobe must be on `PATH` or in a `bin` folder next to the project.

### Build the Windows app

```powershell
.\.venv\Scripts\python -m pip install pyinstaller
.\.venv\Scripts\python packaging\build.py --ffmpeg-dir C:\path\to\ffmpeg\bin
```

This makes `dist\NihadSyncCut\NihadSyncCut.exe` and a release zip. GitHub Actions
builds the same zip with an LGPL FFmpeg on every push and attaches it to a
GitHub release for `v*` tags.

### Layout

| Path | Purpose |
|---|---|
| `syncut/discover.py`, `syncut/survey.py` | Find media, infer roles, quick scan with thumbnails |
| `syncut/media.py` | Probe metadata, decode analysis audio, sound quality |
| `syncut/sync.py` | Audio fingerprints, two-pass refinement with drift, best-microphone linking |
| `syncut/speech.py` | Speech detection, mic levels, voice grouping |
| `syncut/timeline.py` | Master sync, programme and podcast timelines |
| `syncut/export_fcp7.py`, `syncut/export_resolve.py` | Premiere / Resolve output |
| `syncut/engine.py` | The full job pipeline |
| `syncut/server.py`, `syncut/desktop.py`, `syncut/ui/` | Local server, app window, interface (`ui/i18n/ku.json`, `en.json`) |
| `packaging/` | PyInstaller build, icon, third-party notices |
| `PremierePanel/` | UXP panel for Premiere Pro 25.6+ |
| `tests/` | Unit and end-to-end tests with generated shoots |

## License

[MIT](LICENSE) © Nihad Jiad Yousef. Bundled third-party software: [THIRD_PARTY.txt](packaging/THIRD_PARTY.txt).
