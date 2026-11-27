"""Place original recordings on a shared clock using verified audio matches."""
from collections import defaultdict, deque
import math
import numpy as np

HZ=25
SR=16000


def fingerprint(pcm):
    n=len(pcm)//640
    if n<8: return None
    features=np.empty((n,7),np.float32); window=np.hanning(640).astype('f4')
    bands=(2,6,12,24,45,82,138,240)
    for i in range(0,n,1800):
        end=min(i+1800,n); frames=np.asarray(pcm[i*640:end*640],dtype='f4').reshape(-1,640)/32768
        spec=abs(np.fft.rfft(frames*window))**2
        features[i:end]=np.column_stack([np.log1p(spec[:,a:b].sum(1)*50) for a,b in zip(bands,bands[1:])])
    # Local changes suppress constant room noise and differences between microphone responses.
    pad=np.pad(features,((8,8),(0,0)),mode='edge'); cs=np.vstack((np.zeros((1,7)),pad.cumsum(0,dtype='f8')))
    features-=((cs[17:]-cs[:-17])/17).astype('f4')
    scales=np.sqrt((features**2).mean(0)); features/=np.maximum(scales,.24)
    return np.clip(features,-4,4)


def xcorr(a,b):
    length=len(a)+len(b)-1; size=1<<(length-1).bit_length()
    return np.fft.irfft(np.fft.rfft(a,size,axis=0)*np.fft.rfft(b[::-1],size,axis=0),n=size,axis=0)[:length]


def refinement(a,b,guess):
    # Compare several independent waveform regions so a repeated sound cannot establish a lock alone.
    low=max(0,-guess); high=min(len(b)/SR,len(a)/SR-guess)
    width=min(1.45,(high-low)*.28)
    if width<.32: return []
    offsets=[]; margin=int(.10*SR); n=int(width*SR)
    for t in np.linspace(low+.14,high-width-.14,5):
        ib=max(0,int(t*SR)); ia=int(round((ib/SR+guess)*SR)); lo=max(0,ia-margin); hi=min(len(a),ia+n+margin)
        y=np.asarray(b[ib:ib+n],dtype='f8'); x=np.asarray(a[lo:hi],dtype='f8')
        if len(y)!=n or len(x)<n or np.std(y)<10: continue
        y-=y.mean(); x-=x.mean(); yy=np.dot(y,y)
        if yy<1: continue
        cross=xcorr(x,y)[n-1:len(x)]; squares=np.r_[0.,np.cumsum(x*x)]
        corr=np.abs(cross)/np.sqrt(np.maximum(1.,(squares[n:]-squares[:-n])*yy))
        j=int(np.argmax(corr)); quiet=corr.copy(); quiet[max(0,j-40):j+41]=0
        if corr[j]>.12 and corr[j]>max(.04,np.quantile(quiet,.95))*2:
            offsets.append((ib/SR,(lo+j-ib)/SR,float(corr[j])))
    return offsets


def match(a,b):
    A,B=a.feat,b.feat
    if A is None or B is None or min(len(A),len(B))<HZ*2: return None
    n,m=len(A),len(B); lags=np.arange(1-m,n); i=np.maximum(lags,0); j=np.maximum(-lags,0)
    count=np.minimum(n-i,m-j); minimum=min(8*HZ,max(2*HZ,round(min(n,m)*.4)))
    if not np.any(count>=minimum): return None
    # Sum band correlations one at a time to bound memory on long recordings.
    cross=sum(xcorr(A[:,k],B[:,k]) for k in range(A.shape[1])); ea=np.r_[0.,np.cumsum((A*A).sum(1),dtype='f8')]; eb=np.r_[0.,np.cumsum((B*B).sum(1),dtype='f8')]
    score=cross/np.sqrt(np.maximum(1.,(ea[i+count]-ea[i])*(eb[j+count]-eb[j])))
    score[count<minimum]=-1; peak=int(np.argmax(score)); best=float(score[peak]); guess=lags[peak]/HZ
    other=score.copy(); other[max(0,peak-HZ//2):peak+HZ//2+1]=-1
    if best<.25 or best-float(other.max())<.065: return None
    checks=refinement(a.pcm,b.pcm,guess)
    if len(checks)<2: return None
    values=np.array([p[1] for p in checks]); center=float(np.median(values)); good=abs(values-center)<.026
    if good.sum()<2: return None
    span=max(values)-min(values); drift=None
    if len(checks)>=3 and span>.034:
        slope=np.polyfit([p[0] for p in checks],values,1)[0]
        if abs(slope)*(max(p[0] for p in checks)-min(p[0] for p in checks))>.03: drift=span
    offset=float(np.median(values[good])) + a.audio_lead-b.audio_lead
    return offset,round(best,3),drift


class Groups:
    def __init__(self,items): self.parents={c:c for c in items}
    def root(self,c):
        while self.parents[c] is not c:
            self.parents[c]=self.parents[self.parents[c]]; c=self.parents[c]
        return c
    def join(self,a,b): self.parents[self.root(b)]=self.root(a)


def place(clips,trust_tc,fps,log,*,automatic=False,check=lambda:None,progress=lambda *args:None):
    groups=Groups(clips); adj=defaultdict(list); edges=[]
    def join(a,b,offset,why):
        if groups.root(a) is groups.root(b): return
        groups.join(a,b); adj[a].append((b,offset,why)); adj[b].append((a,-offset,why))
    bypath={}
    for c in clips:
        if c.path in bypath: join(bypath[c.path],c,c.video_start-bypath[c.path].video_start,'Same media')
        else: bypath[c.path]=c
    ordered=sorted((c for c in clips if not c.reference),key=lambda c:(c.role!='master',c.priority,c.role=='insert',-c.duration))
    for idx,a in enumerate(ordered):
        progress('sync',idx+1,len(ordered),a.path.name)
        for b in ordered[idx+1:]:
            check()
            if (not automatic and a.group==b.group) or groups.root(a) is groups.root(b): continue
            result=match(a,b)
            if result:
                delta,score,drift=result; join(a,b,delta,'Waveform'); edges.append((a.uid,b.uid,delta,score))
                if drift: b.warnings.append(f'Possible audio clock drift ({drift*1000:.0f} ms). Check the ends.')
        log(f'Sync {idx+1}/{len(ordered)} · {a.path.name}')
    clocks=[c for c in ordered if c.tc_seconds is not None]
    if trust_tc and len(clocks)>1:
        base=clocks[0]; origin=base.tc_seconds
        for c in clocks[1:]:
            delta=c.tc_seconds-origin
            days=round(((c.created-base.created)-delta)/86400) if c.created is not None and base.created is not None else round(-delta/86400)
            delta+=days*86400
            join(base,c,delta,'Shared timecode')
    members=defaultdict(list)
    for c in ordered+[c for c in clips if c.reference]: members[groups.root(c)].append(c)
    parts=[]
    for items in members.values():
        root=items[0]; local={root:0.}; why={root:'Reference'}; queue=deque([root])
        while queue:
            a=queue.popleft()
            for b,delta,tag in adj[a]:
                if b not in local: local[b]=local[a]+delta; why[b]=tag; queue.append(b)
        dates=[c.created-local[c] for c in items if c.created is not None]
        anchors=[c.created-local[c] for c in items if c.created is not None and c.role=='master']
        epoch=float(np.median(anchors or dates)) if dates else None
        if len(dates)>1 and max(dates)-min(dates)>3:
            root.warnings.append('Camera metadata clocks disagree; relative placement follows the sync evidence.')
        inserts_only=all(c.role=='insert' for c in items)
        no_camera=automatic and all(c.role not in ('camera','wide') for c in items)
        if inserts_only or no_camera:
            for c in items:
                c.tail=True
                c.method=('Insert review' if c.role=='insert' else 'Supplemental audio · review' if c.reference else 'No camera sync evidence · audio review')
            parts.append((items,local,epoch,True)); continue
        for c in items: c.method=why[c]
        if len(items)==1 and len(clips)>1:
            root.method='Recording date · review' if dates else 'No sync reference · review'
        parts.append((items,local,epoch,False))
    # Dates place disconnected sessions in chronological order. Undated groups go to review after known sessions.
    body=[p for p in parts if not p[3]]; body.sort(key=lambda p:(p[2] is None,p[2] or 0,-len(p[0])))
    known=[p[2]+min(p[1].values()) for p in body if p[2] is not None]; zero=min(known) if known else 0.; end=0.
    for count,(items,local,epoch,_) in enumerate(body):
        if automatic:
            base=end+(1 if count else 0)-min(local.values())
            if count:
                items[0].warnings.append('Separate recording group. Check its timing against the other cameras.')
        else:
            base=epoch-zero if epoch is not None else end+(1 if count else 0)-min(local.values())
        for c in items: c.start=round((base+local[c])*float(fps))/float(fps)
        if not automatic and epoch is None and count: items[0].warnings.append('No clock relates this recording group to earlier groups; placed after them.')
        end=max(end,max(c.end for c in items))
    tailparts=sorted((p for p in parts if p[3]),key=lambda p:min((c.created for c in p[0] if c.created is not None),default=math.inf))
    for items,local,_,_ in tailparts:
        base=end+1-min(local.values())
        for c in items: c.start=round((base+local[c])*float(fps))/float(fps)
        end=max(c.end for c in items)
    return edges
