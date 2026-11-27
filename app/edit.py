"""Construct frame-based, editable master and programme timelines."""
from bisect import bisect_right
from collections import defaultdict
import numpy as np
from dialogue import clusters,level,merge,voice_vector,sample_wave


def providers(clips,automatic=False):
    sound=[c for c in clips if not c.tail and c.role!='insert' and c.selected]
    edges=sorted(set(t for c in sound for t in (c.start,c.end))); result=[]
    for a,b in zip(edges,edges[1:]):
        active=[c for c in sound if c.start<=a+1e-6 and c.end>=b-1e-6]
        chosen=sorted((c for c in active if c.role=='master'),key=lambda c:(c.priority,c.group,c.uid))[:1]
        microphones=[c for c in active if c.role=='mic']
        if not chosen or (automatic and chosen[0].priority and microphones):
            chosen=microphones
        if not chosen: chosen=sorted(active,key=lambda c:(c.role!='wide',c.group,c.uid))[:1]
        if not chosen: continue
        if result and result[-1][2]==chosen and abs(result[-1][1]-a)<1e-5: result[-1]=(result[-1][0],b,chosen)
        else: result.append((a,b,chosen))
    return result


def speech_ranges(routes):
    return merge((max(a,c.start+l),min(b,c.start+h)) for a,b,cs in routes for c in cs for l,h in c.speech)


def mixed_analysis(routes,clips,camera_names,temp,review,log):
    rows=[]; mics=[c for c in clips if c.role=='mic' and c.speaker and c.pcm is not None]; seen=set()
    if not camera_names: return {},{}
    for a,b,cs in routes:
        if any(c.role=='mic' for c in cs): continue
        if any(c.start<=a+.1 and c.end>=b-.1 for c in mics): continue
        c=cs[0]
        if c.uid in seen or c.pcm is None: continue
        seen.add(c.uid)
        for lo,hi in c.speech:
            if hi-lo<.42: continue
            for start,end in zip((points:=np.linspace(lo,hi,max(1,round((hi-lo)/1.45))+1))[:-1],points[1:]):
                v=voice_vector(c.pcm,start-c.audio_lead,end-c.audio_lead)
                if v is not None: rows.append((c,float(start),float(end),v))
    if not rows: return {},{}
    log('Grouping voices from the mixed track…')
    count=len(camera_names)
    if count==1 and any(c.role=='wide' and not c.speaker for c in clips): count=2
    turns,examples,_=clusters(rows,count); choices=[]
    for i,c,lo,hi in examples:
        file=temp/f'voice-{i}.wav'; sample_wave(c,lo,hi,file)
        choices.append({'id':str(i),'file':str(file),'clip':c.path.name,'at':round((lo+hi)/2,1)})
    mapping=review(choices,camera_names) if choices else {}
    return turns,{int(k):v for k,v in (mapping or {}).items() if v in camera_names}


class Sequence:
    def __init__(self,name,fps):
        self.name=name; self.fps=fps; self.video={}; self.audio={}; self.marks=[]; self.duration=0; self._seen=set()
    def frame(self,sec): return int(round(sec*float(self.fps)))
    def mark(self,pos,name,note='',color='Blue'):
        key=(max(0,int(pos)),name)
        if key not in self._seen:
            self._seen.add(key); self.marks.append({'frame':key[0],'name':str(name),'note':str(note),'color':color})
    def add(self,c,start,end,src,kind,key,name,ch=None,enabled=True):
        if end<=start: return
        tracks=self.video if kind=='video' else self.audio; base=key; lane=1
        while key in tracks and tracks[key]['items'] and tracks[key]['items'][-1]['end']>start:
            lane+=1; key=base+(lane,)
        t=tracks.setdefault(key,{'name':name+(f' · {lane}' if lane>1 else ''),'items':[],'enabled':enabled})
        items=t['items']; src=max(0,src)
        if items and items[-1]['clip'] is c and items[-1]['ch']==ch and items[-1]['end']==start and items[-1]['src']+items[-1]['end']-items[-1]['start']==src:
            items[-1]['end']=end
        else: items.append({'clip':c,'start':start,'end':end,'src':src,'ch':ch})
        self.duration=max(self.duration,end)


def add_sounds(seq,routes,windows):
    for lo,hi,dest in windows:
        for a,b,cs in routes:
            s,e=max(lo,a),min(hi,b)
            if e<=s: continue
            for c in cs:
                for ch in c.selected:
                    tag=c.name+(f' · Ch {ch+1}' if len(c.channels)>1 else '')
                    seq.add(c,dest+seq.frame(s)-seq.frame(lo),dest+seq.frame(e)-seq.frame(lo),seq.frame(s)-seq.frame(c.start),'audio',(c.group,ch),tag,ch)


def make_master(name,clips,fps,routes,automatic=False):
    seq=Sequence(name+' · MASTER SYNC',fps)
    for c in sorted(clips,key=lambda x:(x.start,x.uid)):
        f=seq.frame(c.start); e=seq.frame(c.end)
        if c.role not in ('master','mic'):
            seq.add(c,f,e,0,'video',(0 if c.role!='insert' else 1,c.group),c.name)
        label=('INSERT · ' if c.role=='insert' else '')+c.name
        seq.mark(f,label+' · '+c.path.name,c.method,'Cyan' if c.role=='insert' else 'Blue')
        if c.warnings or 'review' in c.method.lower(): seq.mark(f,'REVIEW · '+c.path.name,' / '.join([c.method]+c.warnings),'Yellow')
    tail=[c for c in clips if c.tail and c.role=='insert']
    if tail: seq.mark(min(seq.frame(c.start) for c in tail),'INSERTS · REVIEW','Unplaced inserts','Orange')
    body=max((c.end for c in clips if not c.tail),default=0); add_sounds(seq,routes,[(0,body,0)])
    if automatic:
        used={c for _,_,items in routes for c in items}
        offset=max(c.group for c in clips)+1
        for c in sorted(clips,key=lambda x:(x.start,x.uid)):
            if c.width or c in used:
                continue
            label='Audio review' if c.tail else 'Alternate audio'
            for ch in c.selected:
                tag=f'{label} · {c.name}' + (f' · Ch {ch+1}' if len(c.channels)>1 else '')
                seq.add(c,seq.frame(c.start),seq.frame(c.end),0,'audio',(offset+c.group,ch),tag,ch,enabled=c.tail)
    return seq


def is_active(time,c):
    idx=bisect_right(c.speech,(time-c.start,float('inf')))-1
    return idx>=0 and c.speech[idx][1]>=time-c.start


def speaker_at(time,mics,routes,turns,mapping):
    available=[c for c in mics if c.start<=time<c.end and c.speaker and c.pcm is not None]
    speaking=[(level(c,time),c.speaker) for c in available if is_active(time,c)]; speaking.sort(reverse=True)
    if speaking:
        if len(speaking)>1 and speaking[0][1]!=speaking[1][1] and speaking[0][0]-speaking[1][0]<5: return None,'Overlap'
        return speaking[0][1],''
    if available: return None,''
    for a,b,cs in routes:
        if a<=time<b:
            c=cs[0]; t=time-c.start; spans=turns.get(c.uid,[]); i=bisect_right(spans,(t,float('inf'),10**6,2.))-1
            if i>=0 and t<spans[i][1]:
                _,_,who,confidence=spans[i]
                if confidence>=.14 and who in mapping: return mapping[who],''
                return None,'Check speaker'
            if is_active(time,c): return None,'Check speaker'
            break
    return None,''


def preserve_no_audio(ranges,routes):
    audible=merge((a,b) for a,b,items in routes if any(c.pcm is not None for c in items))
    preserved=[]
    for start,end in ranges:
        for a,b in audible:
            if b <= start: continue
            if a >= end: break
            if a > start: preserved.append((start,a))
            start=max(start,b)
        if start < end: preserved.append((start,end))
    return preserved


def make_edit(cfg,clips,fps,routes,turns,mapping):
    podcast=cfg['mode']=='podcast'; title='PODCAST' if podcast else 'PROGRAMME'; seq=Sequence(cfg['name']+' · '+title,fps); F=seq.frame
    automatic=bool(cfg.get('media_root'))
    cams=[c for c in clips if c.role in ('wide','camera')]; inserts=[c for c in clips if c.role=='insert']; mics=[c for c in clips if c.role=='mic' and not c.tail]
    camera_ranges=[(c.start,c.end) for c in cams]
    coverage=merge(camera_ranges if automatic else camera_ranges+[(a,b) for a,b,_ in routes])
    speech=speech_ranges(routes)
    if automatic:
        speech=merge((max(a,s),min(b,e)) for a,b in coverage for s,e in speech)
    spans=coverage; no_speech=not speech
    if not podcast and speech:
        padded=merge(((a-cfg['pre'],b+cfg['post']) for a,b in speech),cfg['min_gap'])
        # With no usable audio evidence, preserve that coverage for editorial review.
        unknown=(preserve_no_audio(coverage,routes) if automatic else
                 [(c.start,c.end) for c in cams if not any(a<c.end and b>c.start for a,b,_ in routes)])
        spans=merge([(max(a,x),min(b,y)) for a,b in coverage for x,y in padded if b>x and y>a]+unknown)
    if no_speech and not podcast: seq.mark(0,'REVIEW · no speech confirmed','Full available coverage preserved.','Yellow')
    windows=[]; cursor=0; min_hold=cfg['min_shot']; previous=None; last_switch=-1e12; prior_note=''
    for lo,hi in spans:
        left,right=F(lo),F(hi)
        if right<=left: continue
        windows.append((lo,hi,cursor)); previous=None; last_switch=-1e12; prior_note=''; quiet_since=None; pending=None; pending_since=0.
        # Continuous camera coverage boundaries always take priority over shot hold.
        cuts={left,right}; cuts.update(F(v) for c in cams for v in (c.start,c.end) if lo<v<hi)
        if podcast: cuts.update(range(left,right,max(1,F(.35))))
        cuts=sorted(cuts)
        for s,e in zip(cuts,cuts[1:]):
            t=(s+e)/(2*float(fps)); active=[c for c in cams if c.start<=t<c.end]
            if not active: previous=None; continue
            wide=next((c for c in active if c.role=='wide'),None); note=''; who=None
            if podcast: who,note=speaker_at(t,mics,routes,turns,mapping)
            preferred=next((c for c in active if c.speaker and c.speaker==who),None)
            if preferred is None:
                if who: note='Angle unavailable · '+who
                current=previous if previous in active else None
                if podcast and (note or not who):
                    preferred=wide or current or active[0]
                else:
                    preferred=current or (wide if automatic else None) or active[0]
            if podcast and not who and not note:
                if quiet_since is None: quiet_since=t
                if previous in active and t-quiet_since<1.0: preferred=previous
            else: quiet_since=None
            if podcast and preferred is not previous and previous in active:
                if pending is not preferred: pending=preferred; pending_since=t
                if t-pending_since<.34: preferred=previous
            else: pending=None
            if previous in active and preferred is not previous and (s/float(fps)-last_switch)<min_hold: preferred=previous
            if preferred is not previous:
                seq.mark(cursor+s-left,preferred.name,who or preferred.role,'Blue'); previous=preferred; last_switch=s/float(fps)
            if note and note!=prior_note: seq.mark(cursor+s-left,note,preferred.name,'Yellow')
            prior_note=note; seq.add(preferred,cursor+s-left,cursor+e-left,s-F(preferred.start),'video',(0,0),'Programme')
        cursor+=right-left
    add_sounds(seq,routes,windows); used=set()
    for lo,hi,dest in windows:
        for c in sorted((x for x in inserts if not x.tail),key=lambda x:(x.start,x.uid)):
            s,e=max(F(lo),F(c.start)),min(F(hi),F(c.end))
            if e<=s: continue
            used.add(c.uid); seq.add(c,dest+s-F(lo),dest+e-F(lo),s-F(c.start),'video',(1,c.group),c.name); seq.mark(dest+s-F(lo),'INSERT · '+c.path.name,c.name,'Cyan')
    extras=sorted((c for c in inserts if c.tail or c.uid not in used),key=lambda x:(x.start,x.uid))
    if extras:
        cursor+=F(1); seq.mark(cursor,'INSERTS · REVIEW','Unplaced inserts and inserts outside programme selections','Orange')
        for c in extras:
            n=F(c.duration); seq.add(c,cursor,cursor+n,0,'video',(1,c.group),c.name); seq.mark(cursor,'INSERT · '+c.path.name,c.method,'Cyan'); cursor+=n
    return seq
