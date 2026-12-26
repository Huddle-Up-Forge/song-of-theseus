import { useCallback, useEffect, useRef, useState } from 'react';
import { Download, LoaderCircle, Mic2, Square, Upload } from 'lucide-react';
import { api, watchJob } from './api';
import AudioPlayer from './AudioPlayer';
import VoiceConversionPanel from './VoiceConversionPanel';
import type { Job, VoiceProject } from './types';
import { FlowNext, MixSource, StudioFlow, useStudioFlow } from './StudioFlow';

type Props = {
  initialProjectId: string | null;
  voiceRefresh: number;
  onManage: () => void;
  onCreated: (id: string) => void;
};

export default function VoiceStudio({ initialProjectId, voiceRefresh, onManage, onCreated }: Props) {
  const [project, setProject] = useState<VoiceProject | null>(null);
  const flow = useStudioFlow(project, 'convert');
  const [file, setFile] = useState<File | null>(null);
  const [busy, setBusy] = useState(false);
  const [job, setJob] = useState<Job | null>(null);
  const [volume, setVolume] = useState(100);
  const [error, setError] = useState('');
  const [message, setMessage] = useState('');
  const backingInput = useRef<HTMLInputElement>(null);
  const events = useRef<EventSource | null>(null);
  const isWorking = Boolean(job && ['queued', 'running'].includes(job.status));

  const connect = useCallback((jobId: string, projectId: string) => {
    events.current?.close();
    events.current = watchJob(jobId, (next) => {
      setJob(next);
      if (!['succeeded', 'failed', 'canceled'].includes(next.status)) return;
      events.current?.close();
      if (next.status === 'failed') setError(next.error || '人声转换失败。');
      if (next.status === 'succeeded') setMessage('转换人声已就绪，可以试听。');
      void api.voiceProject(projectId).then(setProject).catch((cause) => setError(cause instanceof Error ? cause.message : '读取工程失败。'));
    });
  }, []);

  useEffect(() => {
    let live = true;
    if (initialProjectId) {
      setBusy(true);
      api.voiceProject(initialProjectId).then((loaded) => {
        if (!live) return;
        setProject(loaded);
        setVolume(loaded.last_generation?.accompaniment_volume_percent ?? 100);
        const active = loaded.jobs.find((item) => ['queued', 'running'].includes(item.status));
        if (active) { setJob(active); connect(active.id, loaded.id); }
      }).catch((cause) => { if (live) setError(cause instanceof Error ? cause.message : '打开工程失败。'); })
        .finally(() => { if (live) setBusy(false); });
    }
    return () => { live = false; events.current?.close(); };
  }, [initialProjectId, connect]);

  const create = async () => {
    if (!file) return;
    setBusy(true); setError(''); setMessage('');
    try {
      const created = await api.createVoiceProject(file);
      setProject(created); setFile(null); setVolume(100);
      window.history.replaceState(null, '', `/?project=${encodeURIComponent(created.id)}&type=voice`);
      onCreated(created.id);
    } catch (cause) { setError(cause instanceof Error ? cause.message : '上传人声失败。'); }
    finally { setBusy(false); }
  };
  const changeBacking = async (selected?: File, remove = false) => {
    if (!project) return;
    setBusy(true); setError(''); setMessage('');
    try {
      setProject(remove ? await api.removeVoiceAccompaniment(project.id) : await api.uploadVoiceAccompaniment(project.id, selected!));
      setMessage('伴奏已更新，重新合成后生效。');
    } catch (cause) { setError(cause instanceof Error ? cause.message : '更新伴奏失败。'); }
    finally { setBusy(false); }
  };
  const mix = async (converted: boolean) => {
    if (!project) return;
    setBusy(true); setError(''); setMessage('');
    try { setProject(await api.mixVoice(project.id, volume, converted)); setMessage('合成音频已就绪。'); }
    catch (cause) { const error = cause instanceof Error ? cause : new Error('合成失败。'); setError(error.message); throw error; }
    finally { setBusy(false); }
  };
  const cancel = async () => {
    if (!job) return;
    try { setJob(await api.cancel(job.id)); }
    catch (cause) { setError(cause instanceof Error ? cause.message : '停止任务失败。'); }
  };
  const locked = busy || isWorking;

  return <>
    {!project && <section className="page-hero"><div><div className="eyebrow"><span className="eyebrow-line" />VOICE CONVERSION <span className="eyebrow-mono">/ 人声转换</span></div><h1>为歌曲，<em>换一种声音。</em></h1><p>上传独立人声，选择转换歌手，试听后与伴奏合成。</p></div></section>}
    {error && <div className="alert alert-error">{error}</div>}
    {message && <div className="voice-setup-hint">{message}</div>}
    {!project ? <section className="panel voice-conversion-panel"><div className="voice-conversion-heading"><div><div className="step-chip"><Mic2 size={13} /> SOURCE</div><h2>上传人声</h2><p>支持 WAV、MP3、FLAC、OGG，最长 10 分钟。建议使用分离后的人声轨。</p></div></div>
      <div className="voice-conversion-controls"><label>人声音频<input type="file" accept=".wav,.mp3,.flac,.ogg" disabled={busy} onChange={(event) => setFile(event.target.files?.[0] || null)} /></label><button className="button button-primary" disabled={!file || busy} onClick={() => void create()}>{busy ? <LoaderCircle size={15} className="spin" /> : <Upload size={15} />}创建人声工作区</button></div>
    </section> : <>
      <section className="panel voice-conversion-panel"><div className="voice-conversion-heading"><div><div className="step-chip">SOURCE</div><h2>{project.title || "输入人声"}</h2><p>{project.voice_filename}</p></div></div><div className="voice-conversion-result"><AudioPlayer variant="master" label="输入人声" src={`/api/projects/${project.id}/assets/voice-source`} durationHint={project.duration} /></div></section>
      <StudioFlow flow={flow} mode="voice" ready mixed={Boolean(project.last_generation)} voice={project.voice_conversion?.voice_name} />
      {job && <section className="panel voice-conversion-panel"><div className="voice-conversion-heading"><div><div className="step-chip">CONVERSION QUEUE</div><h2>{job.label}</h2><p>{Math.round(job.progress * 100)}%</p></div>{isWorking && <button className="button button-danger" onClick={() => void cancel()}><Square size={13} />停止</button>}</div><div className="setup-model-progress"><span style={{ width: `${Math.max(3, job.progress * 100)}%` }} /></div></section>}
      <div className="studio-stage" hidden={flow.stage !== 'convert'}>
      <VoiceConversionPanel key={project.id} projectId={project.id} conversion={project.voice_conversion} busy={locked} refreshToken={voiceRefresh} onManage={onManage}
        onJob={(id) => { const now = new Date().toISOString(); setJob({ id, project_id: project.id, parent_id: null, kind: 'voice_conversion', status: 'queued', progress: 0, label: '等待人声转换', error: null, result: null, created_at: now, updated_at: now }); connect(id, project.id); }} />
      </div>
      <FlowNext flow={flow} ready base="输入人声" voice={project.voice_conversion?.voice_name} />
      {flow.stage === 'mix' && <div className="studio-stage">
      <section className="panel voice-conversion-panel"><div className="voice-conversion-heading"><div><div className="step-chip">MIX</div><h2>混音导出</h2><p>伴奏从文件起点对齐。可合成输入人声或已转换的人声。</p></div></div>
        <MixSource flow={flow} voice={project.voice_conversion?.voice_name} base="输入人声" disabled={locked} />
        <div className="voice-conversion-controls"><input ref={backingInput} type="file" hidden accept=".wav,.mp3,.flac,.ogg" onChange={(event) => { const selected = event.target.files?.[0]; event.target.value = ''; if (selected) void changeBacking(selected); }} />
          <button className="button button-quiet" disabled={locked} onClick={() => backingInput.current?.click()}><Upload size={14} />{project.accompaniment_name || '上传伴奏'}</button>
          {project.accompaniment_name && <button className="button button-quiet" disabled={locked} onClick={() => void changeBacking(undefined, true)}>移除伴奏</button>}
          <label>伴奏音量（%）<input type="number" min={0} max={200} value={volume} disabled={locked} onChange={(event) => setVolume(Math.max(0, Math.min(200, Number(event.target.value) || 0)))} /></label>
          <button className="button button-primary" disabled={locked} onClick={() => void mix(flow.converted).catch(() => undefined)}>合成成品</button>
        </div>
        {project.last_generation && <div className="voice-conversion-result"><div><b>{project.last_generation.voice_converted ? '换声版成品' : '输入人声版成品'}</b></div><AudioPlayer variant="master" label="合成成品" src={`/api/projects/${project.id}/assets/final?v=${encodeURIComponent(project.last_generation.created_at)}`} /><a className="button button-quiet" href={`/api/projects/${project.id}/assets/final`} download><Download size={14} />下载成品</a></div>}
      </section>
      </div>}
    </>}
  </>;
}
