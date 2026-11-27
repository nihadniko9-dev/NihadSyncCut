const ppro = require('premierepro');
const fs = require('uxp').storage.localFileSystem;
const palette = ['Violet','Iris','Caribbean','Lavender','Cerulean','Forest','Rose','Mango','Purple','Blue','Teal','Magenta','Tan','Green','Brown','Yellow'];
const norm = path => String(path).replace(/\//g,'\\').toLowerCase();

async function colorClips(project, folder, byPath) {
  for (const item of await folder.getItems()) {
    const binType = ppro.Constants.ProjectItemType.BIN;
    if (item.type === binType) {
      const nested = ppro.FolderItem.cast(item);
      if (nested) await colorClips(project, nested, byPath);
      continue;
    }
    const clip = ppro.ClipProjectItem.cast(item);
    if (!clip || await clip.isSequence()) continue;
    const label = byPath.get(norm(await clip.getMediaFilePath()));
    const index = palette.indexOf(label);
    if (index >= 0) await project.executeTransaction(actions => actions.addAction(item.createSetColorLabelAction(index)), 'SyncCut camera color');
  }
}

async function nameTracks(project, seq, info) {
  for (const kind of ['video','audio']) {
    const count = kind === 'video' ? await seq.getVideoTrackCount() : await seq.getAudioTrackCount();
    for (let i=0; i<Math.min(count,info[kind].length); i++) {
      const track = kind === 'video' ? await seq.getVideoTrack(i) : await seq.getAudioTrack(i);
      if (typeof track.createSetNameAction === 'function') {
        await project.executeTransaction(actions => actions.addAction(track.createSetNameAction(info[kind][i].name)), 'SyncCut track name');
      }
    }
  }
}

const button = document.getElementById('create');
const status = document.getElementById('status');
button.addEventListener('click', async () => {
  button.disabled=true; status.textContent='';
  try {
    const folder=await fs.getFolder(); if (!folder) return;
    const entries=await folder.getEntries(); const find=name=>entries.find(e=>e.name===name);
    const manifest=find('Project.syncut.json'); const xml=find('Premiere_Project.xml');
    if (!manifest || !xml) throw Error('Choose the result folder containing Project.syncut.json and Premiere_Project.xml.');
    const data=JSON.parse(await manifest.read());
    const clean=data.name.replace(/[<>:"/\\|?*\x00-\x1f]/g,'_').replace(/[. ]+$/,'').slice(0,70)||'SyncCut';
    const base=clean+' - '+data.run; let filename=base+'.prproj'; let n=1;
    while (entries.some(e=>e.name.toLowerCase()===filename.toLowerCase())) filename=base+' ('+(++n)+').prproj';
    const project=await ppro.Project.createProject(folder.nativePath+'\\'+filename);
    if (!project) throw Error('Premiere could not create the new project.');
    const root=await project.getRootItem(); status.textContent='Importing source bins and sequences…';
    const imported=await project.importFiles([xml.nativePath],true,root,false);
    if (!imported) throw Error('Premiere could not import the project XML. Use File > Import and select 01_Master_Sync.xml and 02_Editable_Cut.xml.');
    const seqs=await project.getSequences();
    if (!seqs.length) throw Error('The project opened without sequences. Import the numbered XML timelines from the result folder.');
    const warnings=[];
    try { await colorClips(project,root,new Map(data.media.map(c=>[norm(c.path),c.label]))); } catch(e) { warnings.push('Review camera labels: '+e.message); }
    for (const seq of seqs) {
      const spec=data.sequences.find(s=>s.name===seq.name);
      if (spec) try { await nameTracks(project,seq,spec); } catch(e) { warnings.push('Review track names: '+e.message); }
    }
    if (!(await project.save())) throw Error('The project is open. Use File > Save to save it.');
    status.textContent=filename+'\n'+seqs.length+' editable sequence(s).'+(warnings.length?'\n'+warnings.join('\n'):'');
  } catch(e) { status.textContent=e.message||String(e); }
  finally { button.disabled=false; }
});
