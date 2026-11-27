"""Local voice activity, microphone activity and reviewable mixed-speaker suggestions."""
import os
import wave
from pathlib import Path
import numpy as np

SR=16000


def merge(ranges,gap=0.):
    result=[]
    for start,end in sorted(ranges):
        if end<=start: continue
        if result and start<=result[-1][1]+gap: result[-1]=(result[-1][0],max(end,result[-1][1]))
        else: result.append((start,end))
    return result


class Detector:
    def __init__(self):
        self.session=None; self.name='Adaptive acoustic estimate'
        pf=Path(os.environ.get('ProgramFiles','C:/Program Files'))
        paths=[Path(__file__).resolve().parent.parent/'models/silero_vad.onnx']
        if os.environ.get('SYNCUT_VAD_MODEL'): paths.insert(0,Path(os.environ['SYNCUT_VAD_MODEL']))
        paths+=sorted(pf.glob('BorisFX/Sound Forge Plus/*/Models/Vad/silero_vad.onnx'),reverse=True)
        for path in paths:
            if not path.is_file(): continue
            try:
                import onnxruntime as ort
                options=ort.SessionOptions(); options.intra_op_num_threads=1; options.inter_op_num_threads=1
                session=ort.InferenceSession(str(path),options,providers=['CPUExecutionProvider'])
                session.run(None,{'input':np.zeros((1,576),'f4'),'state':np.zeros((2,1,128),'f4'),'sr':np.array(SR,'i8')})
                self.session=session; self.name='Silero VAD (local CPU)'; break
            except Exception:
                continue

    def intervals(self,pcm):
        if pcm is None or len(pcm)<320: return []
        rates=[]; step=512
        if self.session:
            state=np.zeros((2,1,128),'f4'); context=np.zeros(64,'f4'); rate=np.array(SR,'i8')
            for i in range(0,len(pcm),step):
                f=np.asarray(pcm[i:i+step],dtype='f4')/32768
                if len(f)<step: f=np.pad(f,(0,step-len(f)))
                result,state=self.session.run(None,{'input':np.r_[context,f][None,:],'state':state,'sr':rate})
                rates.append(float(result.ravel()[0])); context=f[-64:]
            on,off=.48,.29
        else:
            window=np.hanning(step); freq=np.fft.rfftfreq(step,1/SR); band=(freq>=110)&(freq<4200)
            for i in range(0,len(pcm)-step+1,step*900):
                x=np.asarray(pcm[i:min(i+step*900,len(pcm))],dtype='f4'); x=x[:len(x)//step*step].reshape(-1,step)/32768
                spec=abs(np.fft.rfft(x*window))**2+1e-12; voice=spec[:,band]; flat=np.exp(np.log(voice).mean(1))/voice.mean(1)
                db=10*np.log10(np.mean(x*x,axis=1)+1e-12)
                act=np.clip((db+57)/24,0,1)*(1-np.minimum(flat,1))*np.minimum(1,1.5*voice.sum(1)/spec.sum(1)); rates.extend(act.tolist())
            on,off=.42,.28
        found=[]; start=None; last=0
        for i,prob in enumerate(rates):
            if start is None and prob>=on: start=i; last=i
            if start is not None:
                if prob>=off: last=i
                if i-last>=7 or i==len(rates)-1:
                    if (last-start+1)*step/SR>=.15: found.append((max(0,(start-1)*step/SR),min(len(pcm)/SR,(last+2)*step/SR)))
                    start=None
        return merge(found,.16)


def local_speech(c,detector):
    c.speech=merge((max(0,a+c.audio_lead), min(c.duration,b+c.audio_lead)) for a,b in detector.intervals(c.pcm))


def level(c,time):
    if c.pcm is None: return -100.
    i=round((time-c.start-c.audio_lead)*SR); n=int(.19*SR)
    x=np.asarray(c.pcm[max(0,i-n):max(0,i+n)],dtype='f4')/32768
    return 10*np.log10(np.mean(x*x)+1e-12) if len(x) else -100.


def voice_vector(pcm,lo,hi):
    x=np.asarray(pcm[max(0,int(lo*SR)):max(0,int(hi*SR))],dtype='f4')/32768
    if len(x)<6400: return None
    frames=np.lib.stride_tricks.sliding_window_view(x,480)[::240]
    energy=np.mean(frames**2,axis=1); keep=energy>max(1e-9,np.quantile(energy,.32),energy.max()*.009)
    if keep.sum()<7: return None
    frames=frames[keep]; powr=abs(np.fft.rfft(frames*np.hanning(480),n=512))**2+1e-10
    # A fixed mel bank, cepstral statistics and voiced pitch. Mapping a cluster to a camera is always explicit.
    edges=700*(np.exp(np.linspace(np.log1p(70/700),np.log1p(7300/700),28))-1)
    freq=np.fft.rfftfreq(512,1/SR); bank=[]
    for a,b,c in zip(edges,edges[1:],edges[2:]): bank.append(np.maximum(0,np.minimum((freq-a)/(b-a),(c-freq)/(c-b))))
    logmel=np.log(np.maximum(1e-9,powr@np.array(bank).T)); axes=np.arange(1,14)[:,None]
    cep=logmel@np.cos(np.pi/26*(np.arange(26)+.5)*axes).T/np.sqrt(13)
    ac=np.fft.irfft(abs(np.fft.rfft(frames,n=1024))**2,n=1024)[:,:241]; ac/=np.maximum(1e-9,ac[:,:1]); zone=ac[:,40:230]; periods=[]
    for row in zone:
        peaks=np.flatnonzero((row[1:-1]>=row[:-2])&(row[1:-1]>row[2:]))+1
        if len(peaks):
            best=max(row[peaks]); valid=peaks[row[peaks]>=max(.38,.9*best)]
            if len(valid): periods.append(40+valid[0])
    pitch=np.log2(SR/np.median(periods)/150) if periods else 0.
    return np.r_[np.median(cep,axis=0),np.std(cep,axis=0)*.42,pitch,pitch,pitch,pitch].astype('f4')


def clusters(rows,k):
    if not rows or k<1: return {},[],[]
    x=np.stack([r[3] for r in rows]); med=np.median(x,axis=0); scale=np.maximum(np.std(x,axis=0),.36); scale[-4:]=max(.20,scale[-1]); x=np.clip((x-med)/scale,-4,4); x[:,-4:]*=1.35
    k=min(k,len(x)); centers=[x[np.argmin(((x-x.mean(0))**2).sum(1))]]
    for i in range(1,k):
        d=np.min([((x-c)**2).sum(1) for c in centers],axis=0)
        if d.max()<1e-6: break
        centers.append(x[np.argmax(d)])
    centers=np.array(centers)
    for _ in range(25):
        d=((x[:,None,:]-centers[None,:,:])**2).mean(2); lab=d.argmin(1)
        update=np.array([x[lab==i].mean(0) if np.any(lab==i) else c for i,c in enumerate(centers)])
        if np.allclose(update,centers,atol=.002): centers=update; break
        centers=update
    dist=((x[:,None,:]-centers[None,:,:])**2).mean(2); lab=dist.argmin(1); output={}; examples=[]
    for i in range(len(centers)):
        choices=np.flatnonzero(lab==i)
        if not len(choices): continue
        best=choices[np.argmin(dist[choices,i])]; examples.append((i,rows[best][0],rows[best][1],rows[best][2]))
    for j,(c,a,b,_) in enumerate(rows):
        order=np.sort(dist[j]); conf=1. if len(order)==1 else (order[1]-order[0])/max(.001,order[1]); output.setdefault(c.uid,[]).append((a,b,int(lab[j]),float(conf)))
    return output,examples,lab.tolist()


def sample_wave(c,a,b,dest):
    start=max(0,(a+b)/2-1.8-c.audio_lead); end=min(len(c.pcm)/SR,start+3.6)
    with wave.open(str(dest),'wb') as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(SR); w.writeframes(c.pcm[int(start*SR):int(end*SR)].tobytes())
