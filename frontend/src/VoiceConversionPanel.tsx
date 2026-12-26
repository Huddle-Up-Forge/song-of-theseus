import { useCallback, useEffect, useState } from 'react';
import { Download, FolderUp, LoaderCircle, Mic2, RefreshCw, Trash2, X } from 'lucide-react';
import { api } from './api';
import AudioPlayer from './AudioPlayer';
import type { VoiceConversion, VoiceModel, VoiceSetup } from './types';

type ManagerProps = { onClose: () => void; onChanged: () => void };

export function VoiceModelManager({ onClose, onChanged }: ManagerProps) {
  const [models, setModels] = useState<VoiceModel[]>([]);
  const [setup, setSetup] = useState<VoiceSetup | null>(null);
  const [name, setName] = useState('');
  const [file, setFile] = useState<File | null>(null);
  const [config, setConfig] = useState<File | null>(null);
  const isArchive = Boolean(file?.name.toLowerCase().endsWith('.zip'));
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [fileKey, setFileKey] = useState(0);
  const refresh = useCallback(async () => {
    const [nextModels, nextSetup] = await Promise.all([api.voiceModels(), api.voiceSetup()]);
    setModels(nextModels);
    setSetup(nextSetup);
  }, []);
  useEffect(() => { void refresh().catch((cause) => setError(String(cause.message || cause))); }, [refresh]);
  useEffect(() => {
    if (setup?.status !== 'installing') return;
    const timer = window.setInterval(() => void refresh().catch((cause) => setError(String(cause.message || cause))), 1500);
    return () => window.clearInterval(timer);
  }, [setup?.status, refresh]);

  const install = async () => {
    setError('');
    try { setSetup(await api.installVoiceSetup()); }
    catch (cause) { setError(cause instanceof Error ? cause.message : '安装失败。'); }
  };
  const importModel = async () => {
    if (busy || !file || !name.trim() || (!isArchive && !config)) return;
    setBusy(true);
    setError('');
    try {
      await api.importVoiceModel(name.trim(), file, isArchive ? undefined : config ?? undefined);
      setName(''); setFile(null); setConfig(null); setFileKey((value) => value + 1);
      await refresh(); onChanged();
    } catch (cause) { setError(cause instanceof Error ? cause.message : '导入失败。'); }
    finally { setBusy(false); }
  };
  const remove = async (model: VoiceModel) => {
    if (!window.confirm(`删除转换歌手“${model.name}”及其本地权重？`)) return;
    setBusy(true); setError('');
    try { await api.deleteVoiceModel(model.id); await refresh(); onChanged(); }
    catch (cause) { setError(cause instanceof Error ? cause.message : '删除失败。'); }
    finally { setBusy(false); }
  };
  const uploadAsset = async (name: string, selected?: File) => {
    if (!selected) return;
    setBusy(true); setError('');
    try { setSetup(await api.uploadVoiceAsset(name, selected)); onChanged(); }
    catch (cause) { setError(cause instanceof Error ? cause.message : '上传失败。'); }
    finally { setBusy(false); }
  };
  const ready = setup?.runtime_ready && setup.assets_ready;
  return <div className="modal-backdrop setup-backdrop" onMouseDown={(event) => { if (event.target === event.currentTarget) onClose(); }}>
    <section className="panel setup-modal voice-manager" role="dialog" aria-modal="true" aria-label="换声歌手库">
      <div className="singer-modal-heading"><div><div className="step-chip"><Mic2 size={13} /> VOICE CONVERSION</div><h2>换声歌手库</h2><p>导入 So-VITS-SVC 4.1 歌手模型，转换时保留输入的人声音高和节奏。</p></div><button className="icon-button" onClick={onClose} aria-label="关闭换声歌手库"><X size={16} /></button></div>
      {error && <div className="alert alert-error">{error}</div>}
      <div className="setup-model-card voice-setup-card"><div className="setup-model-main"><div className="setup-model-heading"><div><b>So-VITS-SVC 4.1</b><span>独立运行环境、ContentVec 和 RMVPE</span></div><i className={ready ? 'ready' : ''}>{ready ? '已就绪' : '待安装'}</i></div>
        {setup?.status === 'installing' && <><div className="setup-model-progress"><span style={{ width: `${Math.max(3, setup.progress * 100)}%` }} /></div><small className="setup-model-message">{setup.message}</small></>}
        {setup?.error && <small className="setup-model-error">{setup.error}</small>}
        {!ready && <button className="button button-primary" disabled={!setup || setup.status === 'installing'} onClick={() => void install()}>{setup?.status === 'installing' ? <LoaderCircle size={14} className="spin" /> : <Download size={14} />}安装转换组件</button>}
      </div></div>
      {setup && !setup.assets_ready && <div className="voice-assets-list"><b>公共权重手动安装</b>{setup.assets.map((asset) => <div className="voice-asset-row" key={asset.name}><span>{asset.name} {asset.ready && '· 已就绪'}</span><a href={asset.url} target="_blank" rel="noreferrer">下载</a><label className="button button-quiet">上传<input type="file" hidden disabled={busy || setup.status === 'installing'} onChange={(event) => { const selected = event.target.files?.[0]; event.target.value = ''; void uploadAsset(asset.name, selected); }} /></label></div>)}</div>}
      <form className="voice-import-form" onSubmit={(event) => { event.preventDefault(); void importModel(); }}>
        <label>歌手名称<input disabled={busy} value={name} maxLength={50} onChange={(event) => setName(event.target.value)} placeholder="例如：主唱音色" /></label>
        <label>歌手权重 (.pth) 或模型包 (.zip)<input key={fileKey} type="file" disabled={busy} accept=".pth,.zip" onChange={(event) => {
          const selected = event.target.files?.[0] || null;
          setFile(selected);
          if (selected?.name.toLowerCase().endsWith('.zip')) setConfig(null);
          setError('');
        }} /></label>
        {!isArchive && <label>配套配置 (.json)<input key={fileKey} type="file" disabled={busy} accept=".json" onChange={(event) => { setConfig(event.target.files?.[0] || null); setError(''); }} /></label>}
        <button className="button button-primary" disabled={busy || !name.trim() || !file || (!isArchive && !config)}>{busy ? <LoaderCircle size={14} className="spin" /> : <FolderUp size={14} />}导入歌手模型</button>
        <small>{isArchive ? 'ZIP 中需包含一个 .pth 和配套的 JSON 配置。' : '直接选择权重和配置即可，无需训练数据集。'}</small>
      </form>
      <div className="singer-list-heading"><b>已导入的转换歌手</b><span>{models.length} 个模型</span></div>
      <div className="voice-model-list">{models.length === 0 ? <div className="singer-library-empty">尚未导入转换歌手。</div> : models.map((model) => <div className="voice-model-row" key={model.id}><div><b>{model.name}</b><small>{Object.keys(model.speakers).join('、')} · {model.encoder}</small></div><button className="icon-button singer-delete-button" disabled={busy} onClick={() => void remove(model)} aria-label={`删除 ${model.name}`}><Trash2 size={14} /></button></div>)}</div>
    </section>
  </div>;
}

type PanelProps = {
  projectId: string;
  conversion: VoiceConversion | null;
  busy: boolean;
  sourceReady?: boolean;
  phraseCount?: number;
  refreshToken: number;
  onManage: () => void;
  onJob: (id: string) => void;
};

export default function VoiceConversionPanel({ projectId, conversion, busy, sourceReady = true, phraseCount = 0, refreshToken, onManage, onJob }: PanelProps) {
  const [models, setModels] = useState<VoiceModel[]>([]);
  const [setup, setSetup] = useState<VoiceSetup | null>(null);
  const [modelId, setModelId] = useState(conversion?.voice_model_id || '');
  const [speaker, setSpeaker] = useState(conversion?.speaker || '');
  const [semitones, setSemitones] = useState(conversion?.semitones || 0);
  const [device, setDevice] = useState<'auto' | 'cuda' | 'cpu'>(conversion?.device || 'auto');
  const [chunkChoice, setChunkChoice] = useState<'phrases' | 4 | 8 | 12 | null>(
    conversion?.chunk_mode === 'fixed' ? conversion.chunk_seconds ?? 8 : null,
  );
  const chunkSeconds = chunkChoice ?? (phraseCount ? 'phrases' : 8);
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState('');
  useEffect(() => {
    let live = true;
    Promise.all([api.voiceModels(), api.voiceSetup()]).then(([nextModels, nextSetup]) => {
      if (!live) return;
      setModels(nextModels); setSetup(nextSetup);
      setModelId((current) => nextModels.some((item) => item.id === current) ? current : nextModels[0]?.id || '');
    }).catch((cause) => { if (live) setError(cause instanceof Error ? cause.message : '读取转换设置失败。'); });
    return () => { live = false; };
  }, [refreshToken, projectId]);
  const model = models.find((item) => item.id === modelId);
  useEffect(() => {
    if (model && !(speaker in model.speakers)) setSpeaker(Object.keys(model.speakers)[0] || '');
  }, [model, speaker]);
  const ready = Boolean(sourceReady && setup?.runtime_ready && setup.assets_ready && model && speaker);
  const convert = async () => {
    setSubmitting(true); setError('');
    try { const job = await api.convertVoice(projectId, modelId, speaker, semitones, device, chunkSeconds); onJob(job.job_id); }
    catch (cause) { setError(cause instanceof Error ? cause.message : '提交转换失败。'); }
    finally { setSubmitting(false); }
  };
  return <section className="panel voice-conversion-panel">
    <div className="voice-conversion-heading"><div><div className="step-chip"><Mic2 size={13} /> VOICE CONVERSION</div><h2>So-VITS-SVC 换声</h2><p>选择目标歌手和音色，转换后可单独试听或下载人声。</p></div><button className="button button-quiet" onClick={onManage}>换声歌手库</button></div>
    {error && <div className="alert alert-error">{error}</div>}
    {(!setup?.runtime_ready || !setup.assets_ready || !models.length) && <div className="voice-setup-hint">{!setup?.runtime_ready || !setup?.assets_ready ? '请先安装 So-VITS-SVC 转换组件。' : '请先导入一个转换歌手。'} <button className="text-button" onClick={onManage}>打开换声歌手库</button></div>}
    <div className="voice-conversion-controls">
      <label>歌手模型<select value={modelId} disabled={busy || submitting || !models.length} onChange={(event) => { setModelId(event.target.value); setSpeaker(''); }}>{!models.length && <option value="">暂无模型</option>}{models.map((item) => <option key={item.id} value={item.id}>{item.name}</option>)}</select></label>
      <label>模型歌手<select value={speaker} disabled={busy || submitting || !model} onChange={(event) => setSpeaker(event.target.value)}>{!model && <option value="">请选择</option>}{model && Object.keys(model.speakers).map((name) => <option key={name} value={name}>{name}</option>)}</select></label>
      <label>音高调整（半音）<input type="number" min="-12" max="12" value={semitones} disabled={busy || submitting} onChange={(event) => setSemitones(Math.max(-12, Math.min(12, Number(event.target.value) || 0)))} /></label>
      <label>计算设备<select value={device} disabled={busy || submitting} onChange={(event) => setDevice(event.target.value as typeof device)}><option value="auto">自动选择</option><option value="cuda">GPU</option><option value="cpu">CPU</option></select></label>
      <label>换声分片<select value={chunkSeconds} disabled={busy || submitting || !sourceReady} onChange={(event) => setChunkChoice(event.target.value === 'phrases' ? 'phrases' : Number(event.target.value) as 4 | 8 | 12)}>
        {phraseCount > 0 && <option value="phrases">按生成分句 · {phraseCount} 句</option>}
        <option value={4}>固定 4 秒 · 省显存</option><option value={8}>固定 8 秒</option><option value={12}>固定 12 秒</option>
      </select></label>
      <button className="button button-primary" disabled={!ready || busy || submitting} onClick={() => void convert()}>{busy || submitting ? <LoaderCircle size={15} className="spin" /> : <RefreshCw size={15} />}转换整轨人声</button>
    </div>
    {sourceReady && chunkSeconds === 'phrases' && <small className="voice-setup-hint">沿用每句起止时间，跳过句间空白。超过 12 秒的长句会在句内分段并平滑衔接。</small>}
    {conversion && <div className="voice-conversion-result"><div><b>转换后人声</b><small>{conversion.voice_name} · {conversion.speaker} · {conversion.semitones > 0 ? '+' : ''}{conversion.semitones} 半音</small></div><AudioPlayer variant="master" label="转换后人声" src={`/api/projects/${projectId}/assets/converted-vocals?v=${encodeURIComponent(conversion.id || conversion.created_at)}`} /><a className="button button-quiet" href={`/api/projects/${projectId}/assets/converted-vocals`} download><Download size={14} />下载人声</a></div>}
  </section>;
}
