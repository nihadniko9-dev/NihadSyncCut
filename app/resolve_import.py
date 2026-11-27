"""Create a new Resolve project from an exported Nihad SyncCut job."""
import json
import os
import sys
from collections import defaultdict
from fractions import Fraction
from pathlib import Path


def connect():
    dev=Path(os.environ.get('PROGRAMDATA','C:/ProgramData'))/'Blackmagic Design/DaVinci Resolve/Support/Developer/Scripting/Modules'
    sys.path.insert(0,str(dev))
    programs=Path(os.environ.get('ProgramFiles','C:/Program Files'))/'Blackmagic Design/DaVinci Resolve'
    if programs.is_dir():
        os.environ.setdefault('RESOLVE_SCRIPT_LIB',str(programs/'fusionscript.dll'))
        if hasattr(os,'add_dll_directory'): global_dll_dirs.append(os.add_dll_directory(str(programs)))
    try:
        import DaVinciResolveScript as api
        app=api.scriptapp('Resolve')
    except (ImportError,OSError) as e: raise RuntimeError('Resolve scripting is unavailable. Use the 64-bit Python runtime or import each timeline XML from Resolve.') from e
    if not app: raise RuntimeError('Open DaVinci Resolve Studio, then enable Preferences > System > General > External scripting using > Local. Retry, or use File > Import > Timeline with the XML files.')
    return app


global_dll_dirs=[]


def create_project(job,app=None):
    data=json.loads((Path(job)/'Project.syncut.json').read_text(encoding='utf8')); app=app or connect(); manager=app.GetProjectManager(); name=data['name']; existing=set(manager.GetProjectListInCurrentFolder() or []); number=1; candidate=name
    while candidate in existing:
        number+=1; candidate=f'{name} ({number})'
    project=manager.CreateProject(candidate)
    if not project: raise RuntimeError('Resolve could not create the new project. Check the current project library.')
    pool=project.GetMediaPool(); root=pool.GetRootFolder(); folders={}; notes=[]
    fps=Fraction(data['fps']); fpstext=str(round(float(fps),3)).rstrip('0').rstrip('.') if fps.denominator!=1 else str(int(fps))
    for k,v in [('timelineFrameRate',fpstext),('timelineResolutionWidth',data['width']),('timelineResolutionHeight',data['height'])]: project.SetSetting(k,str(v))
    for c in data['media']:
        label=c['group']
        if label not in folders: folders[label]=pool.AddSubFolder(root,label)
        if folders[label]: pool.SetCurrentFolder(folders[label])
        items=pool.ImportMedia([c['path']]) or []
        if not items: notes.append('Check media import: '+c['path'])
        for item in items: item.SetClipColor(c['color'])
    pool.SetCurrentFolder(root); byid={c['id']:c for c in data['media']}; created=[]
    for info in data['sequences']:
        timeline=pool.ImportTimelineFromFile(str(Path(job)/info['file']),{'timelineName':info['name'],'importSourceClips':False,'sourceClipsFolders':[f for f in folders.values() if f]})
        if not timeline:
            manager.SaveProject(); raise RuntimeError('Resolve could not import '+info['file']+'. The XML exports are available in the result folder.')
        created.append(timeline); project.SetCurrentTimeline(timeline); start=timeline.GetStartFrame()
        for kind in ('video','audio'):
            for i,track in enumerate(info[kind],1):
                if i>timeline.GetTrackCount(kind): notes.append('Missing track: '+track['name']); continue
                timeline.SetTrackName(kind,i,track['name']); items=timeline.GetItemListInTrack(kind,i) or []; expected={int(v['start']):v for v in track['items']}; checked=set()
                for item in items:
                    frame=int(round(item.GetStart()-start)); entry=expected.get(frame)
                    if entry:
                        media=byid[entry['id']]; item.SetClipColor(media['color']); checked.add(frame)
                        mp=item.GetMediaPoolItem(); actual=mp.GetClipProperty('File Path') if mp else ''
                        if not actual or os.path.normcase(os.path.normpath(actual))!=os.path.normcase(os.path.normpath(media['path'])): notes.append(f'Check relink: {track["name"]} at {frame}')
                if len(checked)!=len(expected): notes.append(f'Check edit positions: {track["name"]} ({len(checked)}/{len(expected)})')
        groups=defaultdict(list)
        for m in info['marks']: groups[m['frame']].append(m)
        imported=timeline.GetMarkers() or {}
        for f,marks in groups.items():
            # Resolve supports a single timeline marker per frame. Keep all coincident labels in its note.
            if f in imported: timeline.DeleteMarkerAtFrame(f)
            main=next((m for m in marks if m['name']=='INSERTS · REVIEW'),next((m for m in marks if m['color']=='Yellow'),marks[0])); note='\n'.join((m['name']+' — '+m['note']).strip(' —') for m in marks)
            color='Sand' if main['color']=='Orange' else main['color']
            if not timeline.AddMarker(f,color,main['name'],note,1,'NihadSyncCut'): notes.append(f'Check marker at frame {f}: '+main['name'])
    if not manager.SaveProject(): raise RuntimeError('Resolve assembled the timelines but could not save the project.')
    return {'project':candidate,'timelines':len(created),'notes':list(dict.fromkeys(notes))}
