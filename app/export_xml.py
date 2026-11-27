"""Final Cut Pro 7 XML interchange for Premiere and Resolve. Never re-encode media."""
from collections import defaultdict
from pathlib import Path
import xml.etree.ElementTree as ET
from media import PALETTE,source_timecode


def put(node,key,value):
    tag=ET.SubElement(node,key); tag.text=str(value); return tag


def rate(node,fps):
    r=ET.SubElement(node,'rate'); put(r,'timebase',round(fps)); put(r,'ntsc','TRUE' if fps.denominator==1001 else 'FALSE')


def timecode(node,fps,tc=''):
    tag=ET.SubElement(node,'timecode'); rate(tag,fps); seconds=source_timecode(tc,fps)
    put(tag,'string',tc if seconds is not None else '00:00:00:00'); put(tag,'frame',round((seconds or 0)*float(fps))); put(tag,'displayformat','DF' if ';' in tc else 'NDF')


def video_format(node,width,height,fps):
    sample=ET.SubElement(node,'samplecharacteristics'); rate(sample,fps); put(sample,'width',width); put(sample,'height',height); put(sample,'anamorphic','FALSE'); put(sample,'pixelaspectratio','square'); put(sample,'fielddominance','none')


def audio_format(node,hz=48000):
    sample=ET.SubElement(node,'samplecharacteristics'); put(sample,'depth',24); put(sample,'samplerate',hz)


def labels(node,c): put(ET.SubElement(node,'labels'),'label2',PALETTE[c.color%len(PALETTE)][1])


class Writer:
    def __init__(self,fps,width,height):
        self.fps=fps; self.width=width; self.height=height; self.defined=set(); self.serial=0
    def file(self,node,c):
        tag=ET.SubElement(node,'file',id=f'file-{c.uid}');
        if c.uid in self.defined: return
        self.defined.add(c.uid); put(tag,'name',c.path.name); uri=c.path.resolve().as_uri()
        if uri.startswith('file:///'): uri='file://localhost/'+uri[8:]
        put(tag,'pathurl',uri); rate(tag,c.fps); put(tag,'duration',round(c.duration*float(c.fps))); timecode(tag,c.fps,c.tc); media=ET.SubElement(tag,'media')
        if c.width: video_format(ET.SubElement(media,'video'),c.width,c.height,c.fps)
        if c.channels:
            a=ET.SubElement(media,'audio'); audio_format(a,c.channels[0][4]); put(a,'channelcount',len(c.channels))
    def clipitem(self,track,entry,kind,master=False):
        c=entry['clip']; self.serial+=1; tag=ET.SubElement(track,'clipitem',id=f'item-{self.serial}'); put(tag,'masterclipid',f'master-{c.uid}'); put(tag,'name',c.path.name); put(tag,'enabled','TRUE'); rate(tag,c.fps)
        length=round(c.duration*float(c.fps)); put(tag,'duration',length); start,end=entry['start'],entry['end']
        if master: start,end,si,so=0,length,0,length
        else: si=round(entry['src']*c.fps/self.fps); so=round((entry['src']+end-start)*c.fps/self.fps)
        put(tag,'start',start); put(tag,'end',end)
        put(tag,'in',max(0,min(si,max(0,length-1)))); put(tag,'out',max(1,min(so,length))); self.file(tag,c)
        if kind=='audio':
            source=ET.SubElement(tag,'sourcetrack'); put(source,'mediatype','audio'); put(source,'trackindex',entry['ch']+1)
        labels(tag,c)
    def master_clip(self,parent,c):
        tag=ET.SubElement(parent,'clip',id=f'master-{c.uid}'); put(tag,'masterclipid',f'master-{c.uid}'); put(tag,'ismasterclip','TRUE'); put(tag,'name',c.path.name); put(tag,'duration',round(c.duration*float(c.fps))); rate(tag,c.fps); media=ET.SubElement(tag,'media')
        if c.width: self.clipitem(ET.SubElement(ET.SubElement(media,'video'),'track'),{'clip':c,'start':0,'end':round(c.duration*float(self.fps)),'src':0,'ch':None},'video',True)
        if c.channels:
            audio=ET.SubElement(media,'audio')
            for j in range(len(c.channels)): self.clipitem(ET.SubElement(audio,'track'),{'clip':c,'start':0,'end':round(c.duration*float(self.fps)),'src':0,'ch':j},'audio',True)
        labels(tag,c)
    def sequence(self,parent,seq,idx):
        tag=ET.SubElement(parent,'sequence',id=f'sequence-{idx}'); put(tag,'name',seq.name); put(tag,'duration',seq.duration); rate(tag,self.fps); timecode(tag,self.fps); media=ET.SubElement(tag,'media')
        for kind,tracks in (('video',seq.video),('audio',seq.audio)):
            outer=ET.SubElement(media,kind); fmt=ET.SubElement(outer,'format')
            if kind=='video': video_format(fmt,self.width,self.height,self.fps)
            else: audio_format(fmt); put(outer,'numOutputChannels',2)
            for key in sorted(tracks):
                t=tracks[key]; tr=ET.SubElement(outer,'track',{'MZ.TrackName':t['name']}); put(tr,'name',t['name'])
                for item in t['items']: self.clipitem(tr,item,kind)
                put(tr,'enabled','TRUE' if t['enabled'] else 'FALSE'); put(tr,'locked','FALSE')
        for m in sorted(seq.marks,key=lambda v:v['frame']):
            mark=ET.SubElement(tag,'marker'); put(mark,'name',m['name']); put(mark,'comment',m['note']); put(mark,'in',m['frame']); put(mark,'out',-1)
        return tag


def write(path,root):
    ET.indent(root,space='  ')
    with path.open('wb') as f:
        f.write(b'<?xml version="1.0" encoding="UTF-8"?>\n<!DOCTYPE xmeml>\n'); f.write(ET.tostring(root,encoding='utf-8'))


def write_xml(out,cfg,clips,sequences,width,height):
    fps=sequences[0].fps; xmlfiles=[]
    for i,seq in enumerate(sequences):
        root=ET.Element('xmeml',version='5'); Writer(fps,width,height).sequence(root,seq,i+1)
        name=('01_Master_Sync.xml' if i==0 else '02_Editable_Cut.xml'); write(out/name,root); xmlfiles.append(name)
    root=ET.Element('xmeml',version='5'); project=ET.SubElement(root,'project'); put(project,'name',cfg['name']); children=ET.SubElement(project,'children'); writer=Writer(fps,width,height)
    grouped=defaultdict(list)
    for c in clips: grouped[c.group].append(c)
    for group,items in grouped.items():
        node=ET.SubElement(children,'bin'); put(node,'name',items[0].name); nested=ET.SubElement(node,'children')
        for c in items: writer.master_clip(nested,c)
    for i,seq in enumerate(sequences): writer.sequence(children,seq,i+1)
    write(out/'Premiere_Project.xml',root)
    return xmlfiles
