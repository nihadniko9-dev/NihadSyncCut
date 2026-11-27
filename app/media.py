"""Read source metadata and decode small, disposable analysis tracks."""
import datetime as dt
import json
import os
import re
import shutil
import subprocess
from dataclasses import dataclass, field
from fractions import Fraction
from pathlib import Path

import numpy as np


EXTS = set('.mp4 .mov .mxf .m4v .mkv .avi .m2ts .mts .ts .webm .mpg .mpeg .m2v .r3d .braw .wmv .flv .vob .3gp .wav .wave .bwf .aif .aiff .aifc .flac .m4a .mp3 .aac .ogg .opus .wma .caf .mka .ac3 .mp2 .w64 .rf64'.split())
FPS = [Fraction(s) for s in ('24000/1001','24','25','30000/1001','30','48','50','60000/1001','60','100','120000/1001','120')]
PALETTE = [('Blue','Iris'),('Orange','Mango'),('Teal','Caribbean'),('Purple','Violet'),('Green','Forest'),('Yellow','Yellow'),('Pink','Rose'),('Navy','Blue'),('Apricot','Lavender'),('Brown','Brown'),('Lime','Green'),('Violet','Magenta'),('Olive','Teal'),('Tan','Tan'),('Beige','Cerulean'),('Chocolate','Purple')]
HIDE = getattr(subprocess, 'CREATE_NO_WINDOW', 0)


def locate_tools():
    pf = Path(os.environ.get('ProgramFiles', 'C:/Program Files'))
    pf86 = Path(os.environ.get('ProgramFiles(x86)', 'C:/Program Files (x86)'))
    bins = [Path(__file__).resolve().parent.parent/'bin', pf/'Topaz Labs LLC/Topaz Video',
            pf86/'Wondershare/Recoverit', Path('C:/ffmpeg/bin')]
    found = []
    for name in ('ffmpeg','ffprobe'):
        custom = os.getenv('SYNCUT_' + name.upper())
        options = [custom, shutil.which(name)] + [str(p/(name+'.exe')) for p in bins]
        exe = next((str(Path(p).resolve()) for p in options if p and Path(p).is_file()), None)
        if not exe:
            raise ValueError('FFmpeg / FFprobe could not be found. Place both programs in the bin folder next to NihadSyncCut.exe or add them to PATH.')
        found.append(exe)
    return found


def run(args, check=None):
    command=[str(x) for x in args]
    with subprocess.Popen(command,stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,stderr=subprocess.PIPE,creationflags=HIDE) as process:
        try:
            while True:
                if check: check()
                try:
                    output,errors=process.communicate(timeout=.25 if check else None)
                    break
                except subprocess.TimeoutExpired:
                    continue
        except BaseException:
            process.kill()
            process.communicate()
            raise
        if process.returncode:
            raise ValueError(errors.decode('utf-8','replace')[-750:] or f'{Path(command[0]).name} exited with {process.returncode}')
        return output


def num(value, default=0.):
    try:
        x = float(value)
        return x if np.isfinite(x) else default
    except (ValueError, TypeError):
        return default


def source_timecode(tc, fps):
    m = re.fullmatch(r'(\d\d):(\d\d):(\d\d)([:;])(\d{2,3})', str(tc or ''))
    if not m: return None
    h,mi,s,sign,f = m.groups(); h,mi,s,f = map(int,(h,mi,s,f)); base = round(fps)
    if h>23 or mi>59 or s>59 or f>=base: return None
    frames = ((h*60+mi)*60+s)*base+f
    if sign==';' and base in (30,60,120):
        drop = round(base/15); minutes = h*60+mi
        if mi%10 and s==0 and f<drop: return None
        frames -= drop*(minutes-minutes//10)
    return frames/float(fps)


@dataclass(eq=False)
class Clip:
    path: Path
    group: int
    name: str
    role: str
    speaker: str
    channel: int
    voice: str
    color: int
    uid: int
    duration: float = 0
    fps: Fraction = Fraction(25)
    width: int = 0
    height: int = 0
    channels: list = field(default_factory=list)
    created: object = None
    tc: str = ''
    tc_seconds: object = None
    video_start: float = 0
    audio_lead: float = 0
    selected: list = field(default_factory=list)
    pcm: object = None
    feat: object = None
    speech: list = field(default_factory=list)
    start: float = 0
    method: str = ''
    tail: bool = False
    warnings: list = field(default_factory=list)
    reference: bool = False
    priority: int = 0
    classification: str = ''

    @property
    def end(self): return self.start+self.duration


def timestamp(text):
    if not text: return None
    try:
        date = dt.datetime.fromisoformat(str(text).replace('Z','+00:00'))
        if date.year < 1971: return None
        if date.tzinfo is None: date=date.replace(tzinfo=dt.timezone.utc)
        return date.timestamp()
    except (OverflowError,ValueError,OSError): return None


def probe_media(path, probe, check=None):
    return json.loads(run([probe,'-v','error','-show_streams','-show_format','-of','json',path],check))


def picture_stream(data):
    return next((s for s in data.get('streams',[]) if s.get('codec_type')=='video' and not s.get('disposition',{}).get('attached_pic')), None)


def read_probe(c, probe, fallback_rate, data=None, check=None):
    if data is None: data=probe_media(c.path,probe,check)
    streams=data.get('streams',[]); fmt=data.get('format',{})
    vid=picture_stream(data)
    audio=[s for s in streams if s.get('codec_type')=='audio' and int(s.get('channels',0))]
    if c.role in ('camera','wide','insert') and vid is None: raise ValueError('No picture in this camera/insert source')
    if c.role in ('master','mic') and not audio: raise ValueError('No audio stream in this sound source')
    c.channels=[(int(s['index']), j, int(s['channels']),num(s.get('start_time')), int(s.get('sample_rate',48000))) for s in audio for j in range(int(s['channels']))]
    if c.channel > len(c.channels): raise ValueError(f'Channel {c.channel} requested, only {len(c.channels)} available')
    if c.channel and audio: c.selected=[c.channel-1]
    elif audio: c.selected=[i for i,t in enumerate(c.channels) if t[0]==audio[0]['index']]
    principal=vid if c.role not in ('master','mic') and vid else (audio[0] if audio else vid)
    if principal is None: raise ValueError('No readable streams')
    c.video_start=num(principal.get('start_time'),num(fmt.get('start_time')))
    c.duration=num(principal.get('duration'),num(fmt.get('duration')))
    if c.duration<=0: raise ValueError('Media duration missing')
    if vid:
        c.width,c.height=int(vid['width']),int(vid['height'])
        for key in ('avg_frame_rate','r_frame_rate'):
            try:
                raw=Fraction(vid.get(key,'0')); near=min(FPS,key=lambda v:abs(v-raw))
                if raw>0:
                    if abs(float(raw-near))<0.13: c.fps=near; break
                    if key=='r_frame_rate': c.fps=near; c.warnings.append('Variable/unusual picture rate; check conform'); break
            except (ValueError,ZeroDivisionError): pass
    else: c.fps=fallback_rate
    if c.selected: c.audio_lead=c.channels[c.selected[0]][3]-c.video_start
    tags={}
    for t in [*(s.get('tags',{}) for s in streams),fmt.get('tags',{}),(vid or {}).get('tags',{})]: tags.update({k.lower():v for k,v in t.items()})
    c.tc=tags.get('timecode',''); c.tc_seconds=source_timecode(c.tc,c.fps)
    c.created=timestamp(tags.get('com.apple.quicktime.creationdate')) or timestamp(tags.get('creation_time'))
    if audio and tags.get('origination_date') and tags.get('origination_time') and c.created is None:
        c.created=timestamp(str(tags['origination_date']).strip()+'T'+str(tags['origination_time']).strip())
    if c.tc_seconds is None and audio and str(tags.get('time_reference','')).isdigit():
        c.tc_seconds=int(tags['time_reference'])/int(audio[0]['sample_rate'])


def decode(c, ffmpeg, temp, check=None):
    if not c.selected: return
    stream,within,_,_,_=c.channels[c.selected[0]]
    path=temp/f'{c.uid}-analysis.s16'
    args=[ffmpeg,'-nostdin','-v','error','-y','-i',c.path,'-map',f'0:{stream}','-vn','-sn','-dn']
    if c.channel: args+=['-af',f'pan=mono|c0=c{within}']
    args+=['-ac', '1','-ar','16000','-f','s16le',path]
    run(args,check)
    if path.stat().st_size>=640: c.pcm=np.memmap(path,dtype='<i2',mode='r')


def release_maps(clips):
    for c in clips:
        if isinstance(c.pcm,np.memmap): c.pcm._mmap.close()
        c.pcm=None
