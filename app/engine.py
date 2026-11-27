import csv
import datetime as dt
import hashlib
from fractions import Fraction
import json
import os
from pathlib import Path
import re
import tempfile
import uuid

from dialogue import Detector,local_speech
from discover import RESULTS_FOLDER,discover
from edit import providers,mixed_analysis,make_master,make_edit
from export_xml import write_xml
from media import Clip,EXTS,FPS,PALETTE,locate_tools,read_probe,decode,release_maps
from sync import fingerprint,place


def safe_name(value):
    s=re.sub(r'[<>:"/\\|?*\x00-\x1f]', '_',value).strip(' .')[:74]
    if not s: return 'Nihad Project'
    if re.match(r'^(CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9])(\.|$)',s,re.I): s='Project '+s
    return s


def validate(raw):
    cfg=dict(raw)
    folder=str(raw.get('media_root') or '').strip().strip('"')
    if folder:
        root=Path(folder).expanduser().resolve()
        if not root.is_dir(): raise ValueError('The media folder could not be found.')
        cfg['media_root']=str(root)
    output=str(raw.get('out') or '').strip().strip('"')
    if output:
        out=Path(output).expanduser().resolve()
        if not out.is_dir(): raise ValueError('Choose an existing output folder.')
        cfg['out']=str(out)
    elif folder:
        cfg['out']=''
    else:
        raise ValueError('Choose an existing output folder.')
    cfg['name']=str(raw.get('name') or '').strip() or (root.name or 'Nihad Project' if folder else '')
    if not cfg['name']: raise ValueError('Project name is required.')
    mode=cfg.get('mode','auto' if folder else 'programme')
    allowed=('auto','programme','podcast','master') if folder else ('programme','podcast','master')
    if mode not in allowed: raise ValueError('Invalid edit mode')
    cfg['mode']=mode
    for key,default,limits in [('pre',5,(0,30)),('post',1,(0,20)),('min_gap',1,(0,60)),('min_shot',2.5,(.5,30))]:
        val=float(cfg.get(key,default));
        if not limits[0]<=val<=limits[1]: raise ValueError('Invalid value for '+key)
        cfg[key]=val
    fps=cfg.get('fps','auto'); cfg['fps']=str(fps); cfg['trust_tc']=cfg.get('trust_tc') is True
    if fps!='auto' and Fraction(str(fps)) not in FPS: raise ValueError('Unsupported timeline frame rate')
    if folder:
        cfg.pop('sources',None)
        return cfg
    cfg.pop('media_root',None)
    cfg['sources']=[dict(r) for r in cfg.get('sources',[])]; names=set()
    for idx,r in enumerate(cfg['sources']):
        r['name']=str(r.get('name','')).strip(); r['path']=str(r.get('path','')).strip().strip('"'); r['speaker']=str(r.get('speaker','')).strip(); r['channel']=int(r.get('channel',0)); r['color']=int(r.get('color',idx))%len(PALETTE)
        if not r['name'] or r['name'].casefold() in names: raise ValueError('Give each source folder a distinct name.')
        names.add(r['name'].casefold())
        if r.get('role') not in ('camera','wide','insert','master','mic') or r['channel']<0: raise ValueError('Invalid source role/channel')
        if not r['path'] or not Path(r['path']).exists(): raise ValueError('Source path not found: '+r['name'])
        r['path']=str(Path(r['path']).resolve())
    if not any(r['role'] in ('wide','camera') for r in cfg['sources']): raise ValueError('Add at least one main camera.')
    return cfg


def jsonfile(path,value): path.write_text(json.dumps(value,ensure_ascii=False,indent=2),encoding='utf-8')


def read_manual(sources,probe,rate,skipped,check,progress):
    seen_cam={}
    inputs=[]
    clips=[]
    for idx,source in enumerate(sources):
        check()
        root=Path(source['path'])
        files=[root] if root.is_file() else sorted((p for p in root.rglob('*') if p.is_file() and p.suffix.lower() in EXTS),key=lambda p:str(p).casefold())
        if not files: skipped.append((str(root),'No supported media found'))
        inputs.extend((idx,source,path) for path in files)
    for uid,(idx,source,path) in enumerate(inputs,1):
        check()
        path=path.resolve()
        progress('scan',uid,len(inputs),path.name)
        camera=source['role'] in ('camera','wide','insert')
        if camera and path in seen_cam:
            raise ValueError(f'{path.name} appears in both {seen_cam[path]} and {source["name"]}. Select non-overlapping camera folders.')
        c=Clip(path,idx,source['name'],source['role'],source['speaker'],source['channel'],'',source['color'],uid)
        try: read_probe(c,probe,rate,check=check)
        except InterruptedError: raise
        except (ValueError,OSError) as error:
            skipped.append((str(path),str(error)))
            continue
        if camera: seen_cam[path]=source['name']
        clips.append(c)
    return clips


def build(raw,log=print,review=lambda samples,names:{},check=lambda:None,progress=lambda *args:None):
    cfg=validate(raw); ff,probe=locate_tools(); rate=Fraction(cfg['fps']) if cfg['fps']!='auto' else Fraction(25)
    setup=dict(cfg)
    automatic=bool(cfg.get('media_root'))
    outroot=Path(cfg['out']) if cfg['out'] else Path(cfg['media_root'])/RESULTS_FOLDER
    skipped=[]; voice_map={}; runid=uuid.uuid4().hex[:6]; stamp=dt.datetime.now().strftime('%Y%m%d-%H%M%S')
    progress('scan',0,0,'')
    if automatic:
        clips,suggested=discover(Path(cfg['media_root']),outroot.resolve(),probe,rate,skipped,check,progress,log)
        if cfg['mode']=='auto': cfg['mode']=suggested
    else:
        clips=read_manual(cfg['sources'],probe,rate,skipped,check,progress)
    cameras=[c for c in clips if c.role in ('wide','camera')]
    if not cameras:
        raise ValueError('No readable camera picture. '+(' / '.join(reason for _,reason in skipped[:2])))
    hero=min(cameras,key=lambda c:(c.role!='wide',-c.duration,c.uid)) if automatic else cameras[0]
    if cfg['fps']=='auto': rate=hero.fps
    check()
    if not cfg['out']:
        try: outroot.mkdir(exist_ok=True)
        except OSError as error:
            raise ValueError('Could not create SyncCut Results. Choose a writable output folder in settings.') from error
    detector=Detector() if cfg['mode']!='master' else None
    label=safe_name(cfg['name']); dest=outroot/f'{label} - {stamp}-{runid}'
    with tempfile.TemporaryDirectory(prefix='NihadSyncCut-') as tmp, tempfile.TemporaryDirectory(prefix='.syncut-',dir=outroot) as stage:
        temp=Path(tmp); out=Path(stage)/'job'; out.mkdir()
        try:
            for index,c in enumerate(clips,1):
                if not c.width: c.fps=rate
                check()
                progress('audio',index,len(clips),c.path.name)
                if c.reference: continue
                try: decode(c,ff,temp,check)
                except InterruptedError: raise
                except (OSError,ValueError) as e: c.warnings.append('Audio decode: '+str(e))
                if c.pcm is not None: c.feat=fingerprint(c.pcm)
            def status(s): check(); log(s)
            edges=place(clips,cfg['trust_tc'],rate,status,automatic=automatic,check=check,progress=progress)
            routes=providers(clips,automatic)
            progress('edit',0,0,'')
            seqs=[make_master(cfg['name'],clips,rate,routes,automatic)]
            turns={}
            if cfg['mode']!='master':
                analyze={c for _,_,cs in routes for c in cs}|{c for c in clips if c.role=='mic' and not c.tail}
                for index,c in enumerate(sorted(analyze,key=lambda x:x.uid),1):
                    check(); progress('edit',index,len(analyze),c.path.name); local_speech(c,detector)
                if cfg['mode']=='podcast' and not automatic:
                    # A named camera is a speaker angle. Wide angles remain a fallback.
                    for c in clips:
                        if c.role in ('camera','mic') and not c.speaker: c.speaker=c.name
                    speakers=list(dict.fromkeys(c.speaker for c in clips if c.role in ('camera','wide') and c.speaker))
                    def choose_voices(samples,names):
                        key_data=([ (str(c.path),c.path.stat().st_size,c.path.stat().st_mtime_ns,c.group,c.channel,c.role,c.speaker) for c in clips],[(s['id'],s['clip'],s['at']) for s in samples],names)
                        signature=hashlib.sha256(json.dumps(key_data,ensure_ascii=False).encode('utf8')).hexdigest()
                        saved=cfg.get('voice_assignment',{})
                        if saved.get('signature')==signature and any(saved.get('mapping',{}).values()): return saved['mapping']
                        chosen=review(samples,names) or {}
                        if any(chosen.values()): cfg['voice_assignment']={'signature':signature,'mapping':chosen}
                        else: cfg.pop('voice_assignment',None)
                        return chosen
                    turns,voice_map=mixed_analysis(routes,clips,speakers,temp,choose_voices,status)
                seqs.append(make_edit(cfg,clips,rate,routes,turns,voice_map))
            check(); progress('export',0,0,''); log('Writing editable timelines…'); files=write_xml(out,cfg,clips,seqs,hero.width,hero.height)
            infos=[]
            for s,file in zip(seqs,files):
                info={'name':s.name,'file':file,'frames':s.duration,'marks':s.marks}
                for kind,tracks in [('video',s.video),('audio',s.audio)]:
                    info[kind]=[{'name':tracks[k]['name'],'enabled':tracks[k]['enabled'],'items':[{'id':v['clip'].uid,'start':v['start'],'end':v['end'],'src':v['src'],'channel':v['ch']} for v in tracks[k]['items']]} for k in sorted(tracks)]
                infos.append(info)
            entries=[{'id':c.uid,'path':str(c.path),'group':c.name,'role':c.role,'speaker':c.speaker,'method':c.method,'position':round(c.start*float(rate)),'duration':c.duration,'source_fps':str(c.fps),'timecode':c.tc,'date':c.created,'tail':c.tail,'color':PALETTE[c.color][0],'label':PALETTE[c.color][1],'warnings':c.warnings} for c in clips]
            for entry,c in zip(entries,clips):
                entry['classification']=c.classification
                entry['reference']=c.reference
            vad=detector.name if detector else ''
            report={'format':1,'name':cfg['name'],'run':runid,'fps':str(rate),'width':hero.width,'height':hero.height,'mode':cfg['mode'],'media_root':cfg.get('media_root',''),'sequences':infos,'media':entries,'audio_matches':edges,'voice_map':voice_map,'vad':vad,'skipped':skipped}
            if automatic: setup['detected_mode']=cfg['mode']
            else: setup=cfg
            jsonfile(out/'Project.syncut.json',report); jsonfile(out/'Setup.json',setup)
            with (out/'Sync_Report.csv').open('w',newline='',encoding='utf-8-sig') as file:
                w=csv.writer(file); w.writerow(['Source','File','Timeline frame','Sync evidence','Notes','Role','Classification'])
                for c in sorted(clips,key=lambda x:x.start): w.writerow([c.name,str(c.path),round(c.start*float(rate)),c.method,' | '.join(c.warnings),c.role,c.classification])
                for p,r in skipped: w.writerow(['Skipped',p,'','Review',r,'',''])
            check()
            os.rename(out,dest)
        finally: release_maps(clips)
    needs_review=[c for c in clips if c.warnings or 'review' in c.method.lower()]
    review_items=[{'file':c.path.name,'note':' / '.join([c.method,*c.warnings])} for c in needs_review]
    review_items.extend({'file':Path(path).name,'note':reason} for path,reason in skipped)
    edit_checks=[mark for mark in seqs[1].marks if mark['color']=='Yellow'] if len(seqs)>1 else []
    return {'dir':str(dest),'name':cfg['name'],'run':runid,'clips':len(clips),'video':sum(bool(c.width) for c in clips),
            'audio':sum(not c.width for c in clips),'matches':len(edges),'inserts':sum(c.tail and c.role=='insert' for c in clips),
            'skipped':len(skipped),'reviews':len(needs_review),'review_items':review_items[:16],
            'edit_checks':len(edit_checks),'edit_review':edit_checks[:16],
            'vad':vad,'mode':cfg['mode'],'timelines':len(seqs)}
