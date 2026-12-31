import { useCallback, useEffect, useRef, useState } from 'react';
import {
  AudioLines, Check, ChevronDown, ChevronRight, Clock3, Cpu,
  Download, FileAudio, FileMusic, FileText, Headphones, LoaderCircle, Music2, Play, Plus,
  Copy, FolderOpen, Home, Mic2, Pencil, Radio, RefreshCw, Sparkles, Square, Trash2, Upload, Volume2, WandSparkles, X,
  Settings2,
} from 'lucide-react';
import { api, uploadProject, watchJob } from './api';
import type { Health, SingingEngine, Job, Project, SetupModels, SetupModel, WorkspaceSummary } from './types';
import { EnginePicker } from './EnginePicker';
import { FlowGuide, FlowNext, MixSource, RenderRequired, StudioFlow, useStudioFlow } from './StudioFlow';
import MidiStudio from './MidiStudio';
import AudioPlayer from './AudioPlayer';
import VoiceConversionPanel, { VoiceModelManager } from './VoiceConversionPanel';
import VoiceStudio from './VoiceStudio';

const LOCAL_PROJECT_KEY = 'yingstudio:last-project';
const SETUP_DISMISSED_KEY = 'yingstudio:model-setup-dismissed';
const TERMINAL = ['succeeded', 'failed', 'canceled'];
const lyricsDraftKey = (id: string) => `yingstudio:lyrics:${id}`;
const originalLyricsDraftKey = (id: string) => `yingstudio:lyrics-original:${id}`;
const voiceReferenceDraftKey = (id: string) => `yingstudio:voice-reference:${id}`;

type LyricsDraftSnapshot = {
  projectId: string;
  lyrics: string[];
  originals: string[];
  voiceReferenceIndices: (number | null)[];
  signature: string;
  revision: number;
};

function formatClock(seconds: number) {
  const mins = Math.floor(seconds / 60).toString().padStart(2, '0');
  const secs = Math.floor(seconds % 60).toString().padStart(2, '0');
  return `${mins}:${secs}`;
}

function formatLrcTimestamp(seconds: number) {
  const totalCentiseconds = Math.max(0, Math.round(seconds * 100));
  const mins = Math.floor(totalCentiseconds / 6000).toString().padStart(2, '0');
  const wholeSeconds = Math.floor(totalCentiseconds / 100) % 60;
  const centiseconds = totalCentiseconds % 100;
  const secs = `${wholeSeconds.toString().padStart(2, '0')}.${centiseconds.toString().padStart(2, '0')}`;
  return `${mins}:${secs}`;
}

function safeDownloadName(value: string) {
  const clean = value.replace(/[<>:"/\\|?*\u0000-\u001F]/g, '_').trim();
  return clean || 'Song of Theseus';
}

function parseLrcTimestamp(value: string): number | null {
  const match = value.trim().match(/^(\d{1,3}):([0-5]?\d)(?:[.:](\d{1,3}))?$/);
  if (!match) return null;
  const minutes = Number(match[1]);
  const seconds = Number(match[2]);
  const fraction = match[3] ? Number(`0.${match[3]}`) : 0;
  return Math.round((minutes * 60 + seconds + fraction) * 100) / 100;
}

const timingDraftKey = (projectId: string, index: number, edge: 'start' | 'end') => `${projectId}:${index}:${edge}`;

function statusLabel(status?: string) {
  if (status === 'running') return '正在执行';
  if (status === 'queued') return '排队中';
  if (status === 'succeeded') return '已完成';
  if (status === 'failed') return '失败';
  if (status === 'canceled') return '已取消';
  return '等待中';
}

function projectAsset(id: string, asset: string) {
  return `/api/projects/${id}/assets/${asset}`;
}

function workspaceDate(value: string) {
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return '时间未知';
  return date.toLocaleString('zh-CN', {
    month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit',
  });
}

function workspaceState(status: string) {
  if (status === 'ready') return '可继续';
  if (status === 'preparing') return '准备中';
  if (status === 'failed') return '需要重试';
  return status;
}

type WorkspaceHomeProps = {
  workspaces: WorkspaceSummary[];
  loading: boolean;
  error: string;
  onRefresh: () => void;
  onNewRewrite: () => void;
  onNewMidi: () => void;
  onNewVoice: () => void;
  onOpen: (workspace: WorkspaceSummary) => void;
  onRename: (workspace: WorkspaceSummary) => void;
  onDuplicate: (workspace: WorkspaceSummary) => void;
  duplicatingId: string | null;
  onDelete: (workspace: WorkspaceSummary) => void;
};

function WorkspaceHome({ workspaces, loading, error, onRefresh, onNewRewrite, onNewMidi, onNewVoice, onOpen, onRename, onDuplicate, duplicatingId, onDelete }: WorkspaceHomeProps) {
  return (
    <div className="workspace-home">
      <section className="workspace-home-hero">
        <div>
          <div className="eyebrow"><span className="eyebrow-line" />SONG OF THESEUS <span className="eyebrow-mono">/ 工作区中心</span></div>
          <h1>从上次停下的地方，<em>继续创作。</em></h1>
          <p>历史工程和歌词草稿保存在这台电脑上；打开任意工作区即可接着编辑。</p>
        </div>
        <div className="workspace-home-actions">
          <button className="button button-primary" onClick={onNewRewrite}><Plus size={15} />新建逐句改唱</button>
          <button className="button button-quiet" onClick={onNewMidi}><FileMusic size={15} />新建 MIDI 填词</button>
          <button className="button button-quiet" onClick={onNewVoice}><Mic2 size={15} />新建人声转换</button>
        </div>
      </section>

      <section className="workspace-library panel">
        <div className="workspace-library-head">
          <div><div className="step-chip"><FolderOpen size={13} /> WORKSPACE LIBRARY</div><h2>历史工作区</h2><p>选择一个项目，恢复歌词、时间点和未完成的任务。</p></div>
          <button className="button button-quiet" onClick={onRefresh}><RefreshCw size={13} />刷新</button>
        </div>
        {error && <div className="workspace-error">{error}</div>}
        {loading ? (
          <div className="workspace-empty"><LoaderCircle size={18} className="spin" />正在读取本机工作区…</div>
        ) : workspaces.length === 0 ? (
          <div className="workspace-empty"><FolderOpen size={20} /><span>这里还没有历史工程。新建工作区开始创作。</span></div>
        ) : (
          <div className="workspace-list">
            {workspaces.map((item) => (
              <article className="workspace-card" key={item.id}>
                <span className={`workspace-card-icon ${item.workflow_type}`}>
                  {item.workflow_type === 'midi' ? <FileMusic size={18} /> : item.workflow_type === 'voice' ? <Mic2 size={18} /> : <Music2 size={18} />}
                </span>
                <span className="workspace-card-main">
                  <span className="workspace-card-title"><b>{item.title}</b><i className={item.status === 'failed' ? 'failed' : item.status === 'preparing' ? 'preparing' : ''}>{workspaceState(item.status)}</i></span>
                  <span className="workspace-card-meta">
                    <span>{item.workflow_type === 'midi' ? 'MIDI 填词' : item.workflow_type === 'voice' ? '人声转换' : '逐句改唱'}</span><span>·</span>
                    <span>{formatClock(item.duration)}</span><span>·</span>
                    <span>{item.line_count} 句</span>
                    {item.singer_name && <><span>·</span><span>歌手 {item.singer_name}</span></>}
                  </span>
                </span>
                <span className="workspace-card-date"><Clock3 size={12} />{workspaceDate(item.updated_at || item.created_at)}</span>
                <button className="workspace-card-open" onClick={() => onOpen(item)}>继续<ChevronRight size={15} /></button>
                <span className="workspace-card-actions">
                  <button className="workspace-card-action" onClick={() => onRename(item)} aria-label={`重命名工作区 ${item.title}`} title="重命名"><Pencil size={13} /><span>重命名</span></button>
                  <button className="workspace-card-action" onClick={() => onDuplicate(item)} disabled={duplicatingId !== null || item.status !== 'ready'} aria-label={`复制工作区 ${item.title}`} title={item.status === 'ready' ? '复制项目' : '项目准备完成后可复制'}>{duplicatingId === item.id ? <LoaderCircle size={13} className="spin" /> : <Copy size={13} />}<span>{duplicatingId === item.id ? '复制中' : '复制'}</span></button>
                  <button className="workspace-card-action workspace-card-delete" onClick={() => onDelete(item)} aria-label={`删除工作区 ${item.title}`} title="删除"><Trash2 size={13} /><span>删除</span></button>
                </span>
              </article>
            ))}
          </div>
        )}
      </section>
    </div>
  );
}

function App() {
  const initialParams = new URLSearchParams(window.location.search);
  const initialProjectId = initialParams.get('project')?.trim() || '';
  const initialType = initialParams.get('type');
  const initialWorkspace = initialType === 'midi' || initialType === 'voice' ? initialType : 'rewrite';
  const [workspace, setWorkspace] = useState<'rewrite' | 'midi' | 'voice'>(initialWorkspace);
  const [showHome, setShowHome] = useState(!initialProjectId);
  const [initialMidiProjectId, setInitialMidiProjectId] = useState<string | null>(initialWorkspace === 'midi' && initialProjectId ? initialProjectId : null);
  const [initialVoiceProjectId, setInitialVoiceProjectId] = useState<string | null>(initialWorkspace === 'voice' && initialProjectId ? initialProjectId : null);
  const [health, setHealth] = useState<Health | null>(null);
  const [setupModels, setSetupModels] = useState<SetupModels | null>(null);
  const [showSettings, setShowSettings] = useState(false);
  const [setupError, setSetupError] = useState('');
  const [setupActionId, setSetupActionId] = useState('');
  const [setupUploadProgress, setSetupUploadProgress] = useState<Record<string, number>>({});
  const [project, setProject] = useState<Project | null>(null);
  const flow = useStudioFlow(project);
  const [workspaces, setWorkspaces] = useState<WorkspaceSummary[]>([]);
  const [workspacesLoading, setWorkspacesLoading] = useState(true);
  const [workspacesError, setWorkspacesError] = useState('');
  const [duplicatingWorkspaceId, setDuplicatingWorkspaceId] = useState<string | null>(null);
  const [activeJob, setActiveJob] = useState<Job | null>(null);
  const [selectedIndex, setSelectedIndex] = useState(0);
  const [steps, setSteps] = useState(32);
  const [pitchShift, setPitchShift] = useState(0);
  const [reusable, setReusable] = useState<Set<number> | null>(null);
  const [accompanimentVolumePercent, setAccompanimentVolumePercent] = useState(100);
  const [useFullSongAccompaniment, setUseFullSongAccompaniment] = useState(false);
  const [normalizeVocals, setNormalizeVocals] = useState(true);
  const [targetVocalLufs, setTargetVocalLufs] = useState(-18);
  const [denoiseStrength, setDenoiseStrength] = useState(0);
  const [vocalMixBusy, setVocalMixBusy] = useState(false);
  const [audioFile, setAudioFile] = useState<File | null>(null);
  const [lrcFile, setLrcFile] = useState<File | null>(null);
  const [lrcText, setLrcText] = useState('');
  const [autoTranscribe, setAutoTranscribe] = useState(true);
  const [showVoiceManager, setShowVoiceManager] = useState(false);
  const [voiceRefresh, setVoiceRefresh] = useState(0);
  const [uploadProgress, setUploadProgress] = useState<number | null>(null);
  const [audition, setComparison] = useState<{ index: number; mode: 'original' | 'generated'; src: string; autoPlay?: boolean } | null>(null);
  const comparison = audition?.index === selectedIndex ? audition : null;
  useEffect(() => {
    if (flow.stage !== 'edit' || audition?.index !== selectedIndex) {
      setComparison(current => current?.autoPlay ? { ...current, autoPlay: false } : current);
    }
  }, [flow.stage, selectedIndex, audition]);
  const [previewJobs, setPreviewJobs] = useState<Record<number, Job>>({});
  const [timingDrafts, setTimingDrafts] = useState<Record<string, string>>({});
  const [timingSaving, setTimingSaving] = useState(false);
  const [switching, setSwitching] = useState(false);
  const [lineMutationSaving, setLineMutationSaving] = useState(false);
  const [showAddLine, setShowAddLine] = useState(false);
  const [newLineText, setNewLineText] = useState('');
  const [newLineStart, setNewLineStart] = useState('');
  const [newLineEnd, setNewLineEnd] = useState('');
  const [isDragging, setIsDragging] = useState(false);
  const [toast, setToast] = useState('');
  const [error, setError] = useState('');
  const [draftSaveStatus, setDraftSaveStatus] = useState<'saved' | 'saving' | 'error'>('saved');
  const [draftSaveError, setDraftSaveError] = useState('');
  const [showLrcPaste, setShowLrcPaste] = useState(false);
  const [collapsed, setCollapsed] = useState(false);
  const fileInput = useRef<HTMLInputElement>(null);
  const lrcInput = useRef<HTMLInputElement>(null);
  const eventSources = useRef(new Map<string, EventSource>());
  const latestLyricsDraftRef = useRef<LyricsDraftSnapshot | null>(null);
  const lyricsSaveWorkerRef = useRef<Promise<void> | null>(null);
  const savedLyricsSignaturesRef = useRef(new Map<string, string>());
  const failedLyricsSignatureRef = useRef<string | null>(null);
  const lyricsRevisionRef = useRef(0);
  const saveLyricsQueueRef = useRef<(() => Promise<void>) | null>(null);

  const refreshSetupModels = useCallback(async () => {
    const next = await api.setupModels();
    setSetupModels(next);
    if (next.ready) localStorage.setItem(SETUP_DISMISSED_KEY, '1');
    return next;
  }, []);

  const openSettings = () => {
    setShowSettings(true);
    setSetupError('');
    void refreshSetupModels().catch((cause) => setSetupError(cause instanceof Error ? cause.message : '读取模型状态失败。'));
  };

  const downloadSetupModel = async (model: SetupModel) => {
    setSetupError('');
    setSetupActionId(model.id);
    try {
      setSetupModels(await api.downloadModel(model.id));
    } catch (cause) {
      setSetupError(cause instanceof Error ? cause.message : '无法开始下载模型。');
      void refreshSetupModels().catch(() => undefined);
    } finally {
      setSetupActionId('');
    }
  };

  const uploadSetupModel = async (model: SetupModel, file: File) => {
    setSetupError('');
    setSetupUploadProgress((current) => ({ ...current, [model.id]: 0 }));
    setSetupActionId(model.id);
    try {
      setSetupModels(await api.uploadModel(model.id, file, (percent) => setSetupUploadProgress((current) => ({ ...current, [model.id]: percent }))));
      setSetupError('');
    } catch (cause) {
      setSetupError(cause instanceof Error ? cause.message : '模型文件安装失败。');
      void refreshSetupModels().catch(() => undefined);
    } finally {
      setSetupActionId('');
      setSetupUploadProgress((current) => { const next = { ...current }; delete next[model.id]; return next; });
    }
  };

  const refreshProject = useCallback(async (id: string) => {
    const next = await api.project(id);
    // Project metadata is persisted by the API, while unsaved lyric edits live
    // in localStorage. Merge the browser draft on every refresh so a completed
    // preview/job cannot silently reset the text the user is editing.
    try {
      const draft = JSON.parse(localStorage.getItem(lyricsDraftKey(id)) || 'null') as string[] | null;
      const originalDraft = JSON.parse(localStorage.getItem(originalLyricsDraftKey(id)) || 'null') as string[] | null;
      const referenceDraft = JSON.parse(localStorage.getItem(voiceReferenceDraftKey(id)) || 'null') as (number | null)[] | null;
      if (Array.isArray(draft) || Array.isArray(originalDraft) || Array.isArray(referenceDraft)) {
        next.segments = next.segments.map((line, index) => ({
          ...line,
          edited: Array.isArray(draft) && typeof draft[index] === 'string' ? draft[index] : line.edited,
          original: Array.isArray(originalDraft) && typeof originalDraft[index] === 'string' ? originalDraft[index] : line.original,
          voice_reference_index: Array.isArray(referenceDraft) && (referenceDraft[index] === null || typeof referenceDraft[index] === 'number') ? referenceDraft[index] : line.voice_reference_index,
        }));
      }
    } catch {
      localStorage.removeItem(lyricsDraftKey(id));
      localStorage.removeItem(originalLyricsDraftKey(id));
      localStorage.removeItem(voiceReferenceDraftKey(id));
    }
    setProject(next);
    return next;
  }, []);

  const refreshWorkspaces = useCallback(async () => {
    setWorkspacesError('');
    try {
      setWorkspaces(await api.workspaces());
    } catch (cause) {
      setWorkspacesError(cause instanceof Error ? cause.message : '读取历史工作区失败。');
    } finally {
      setWorkspacesLoading(false);
    }
  }, []);

  const openWorkspace = (item: WorkspaceSummary) => {
    window.location.assign(`/?project=${encodeURIComponent(item.id)}&type=${item.workflow_type}`);
  };

  const renameWorkspace = async (item: WorkspaceSummary) => {
    const requested = window.prompt('修改工作区名称', item.title);
    if (requested === null) return;
    const title = requested.trim();
    if (!title || title === item.title) return;
    try {
      const result = await api.renameWorkspace(item.id, title);
      setWorkspaces((current) => current.map((workspaceItem) => workspaceItem.id === item.id ? { ...workspaceItem, title: result.title } : workspaceItem));
      setProject((current) => current?.id === item.id ? { ...current, title: result.title } : current);
      setToast(`工作区已重命名为「${result.title}」。`);
      window.setTimeout(() => setToast(''), 4200);
    } catch (cause) {
      setWorkspacesError(cause instanceof Error ? cause.message : '重命名工作区失败。');
    }
  };

  const deleteWorkspace = async (item: WorkspaceSummary) => {
    const accepted = window.confirm(`删除工作区「${item.title}」？其中的音频、歌词、试听和生成结果都会从本机移除。`);
    if (!accepted) return;
    try {
      await api.deleteWorkspace(item.id);
      setWorkspaces((current) => current.filter((workspaceItem) => workspaceItem.id !== item.id));
      if (project?.id === item.id) setProject(null);
      localStorage.removeItem(lyricsDraftKey(item.id));
      localStorage.removeItem(voiceReferenceDraftKey(item.id));
      if (localStorage.getItem(LOCAL_PROJECT_KEY) === item.id) localStorage.removeItem(LOCAL_PROJECT_KEY);
      if (localStorage.getItem('yingstudio:last-midi-project') === item.id) localStorage.removeItem('yingstudio:last-midi-project');
      localStorage.removeItem(originalLyricsDraftKey(item.id));
      setComparison((current) => current?.index !== undefined && project?.id === item.id ? null : current);
      setPreviewJobs((current) => project?.id === item.id ? {} : current);
      setToast(`已删除工作区「${item.title}」。`);
      window.setTimeout(() => setToast(''), 4200);
    } catch (cause) {
      setWorkspacesError(cause instanceof Error ? cause.message : '删除工作区失败。');
    }
  };

  const duplicateWorkspace = async (projectId: string) => {
    setDuplicatingWorkspaceId(projectId);
    setWorkspacesError('');
    try {
      if (project?.id === projectId && project.status === 'ready') {
        await saveLyricsQueueRef.current?.();
      }
      const duplicated = await api.duplicateWorkspace(projectId);
      window.location.assign(`/?project=${encodeURIComponent(duplicated.id)}&type=${duplicated.workflow_type}`);
    } catch (cause) {
      const message = cause instanceof Error ? cause.message : '复制工作区失败。';
      if (showHome) setWorkspacesError(message);
      else setError(message);
      setDuplicatingWorkspaceId(null);
    }
  };

  const connectJob = useCallback((jobId: string, projectId: string, previewIndex?: number) => {
    eventSources.current.get(jobId)?.close();
    const events = watchJob(jobId, (job) => {
      if (previewIndex === undefined) {
        setActiveJob(job);
      } else {
        setPreviewJobs((current) => ({ ...current, [previewIndex]: job }));
      }
      if (!TERMINAL.includes(job.status)) return;
      eventSources.current.get(jobId)?.close();
      eventSources.current.delete(jobId);
      if (job.status === 'failed') setError(job.error || '任务失败，请查看状态详情。');
      if (job.status === 'succeeded') {
        setError('');
        setToast(job.label || '任务已完成');
        window.setTimeout(() => setToast(''), 4200);
        if (previewIndex !== undefined) {
          setComparison({
            index: previewIndex,
            mode: 'generated',
            src: `/api/projects/${projectId}/lines/${previewIndex}/preview/generated?t=${Date.now()}`,
            autoPlay: true,
          });
        }
      }
      void refreshProject(projectId).catch(() => undefined);
    });
    eventSources.current.set(jobId, events);
  }, [refreshProject]);

  useEffect(() => {
    let live = true;
    const refresh = () => {
      api.health().then((value) => live && setHealth(value)).catch(() => live && setHealth(null));
    };
    refresh();
    api.setupModels().then((value) => {
      if (!live) return;
      setSetupModels(value);
      if (value.ready) {
        localStorage.setItem(SETUP_DISMISSED_KEY, '1');
      } else if (localStorage.getItem(SETUP_DISMISSED_KEY) !== '1') {
        setShowSettings(true);
      }
    }).catch(() => undefined);
    void refreshWorkspaces();
    const workspaceTimer = window.setInterval(() => void refreshWorkspaces(), 15000);
    const timer = window.setInterval(refresh, 5000);
    const requestedProject = new URLSearchParams(window.location.search).get('project')?.trim();
    const requestedType = new URLSearchParams(window.location.search).get('type');
    if (requestedProject && requestedType !== 'midi' && requestedType !== 'voice') {
      setShowHome(false);
      localStorage.setItem(LOCAL_PROJECT_KEY, requestedProject);
      api.project(requestedProject).then((saved) => {
        if (!live) return;
        try {
          const draft = JSON.parse(localStorage.getItem(lyricsDraftKey(requestedProject)) || 'null') as string[] | null;
          const originalDraft = JSON.parse(localStorage.getItem(originalLyricsDraftKey(requestedProject)) || 'null') as string[] | null;
          const referenceDraft = JSON.parse(localStorage.getItem(voiceReferenceDraftKey(requestedProject)) || 'null') as (number | null)[] | null;
          if (Array.isArray(draft) || Array.isArray(originalDraft) || Array.isArray(referenceDraft)) {
            saved.segments = saved.segments.map((line, index) => ({
              ...line,
              edited: Array.isArray(draft) && typeof draft[index] === 'string' ? draft[index] : line.edited,
              original: Array.isArray(originalDraft) && typeof originalDraft[index] === 'string' ? originalDraft[index] : line.original,
              voice_reference_index: Array.isArray(referenceDraft) && (referenceDraft[index] === null || typeof referenceDraft[index] === 'number') ? referenceDraft[index] : line.voice_reference_index,
            }));
          }
        } catch {
          localStorage.removeItem(lyricsDraftKey(requestedProject));
          localStorage.removeItem(originalLyricsDraftKey(requestedProject));
          localStorage.removeItem(voiceReferenceDraftKey(requestedProject));
        }
        setProject(saved);
        const unfinished = saved.jobs.find((job) => job.status === 'queued' || job.status === 'running');
        const latest = unfinished || saved.jobs[0];
        if (latest && !latest.parent_id) {
          if (latest.kind === 'preview') {
            const index = (latest as Job & { line_index?: number }).line_index;
            if (typeof index === 'number') {
              const isBusy = latest.status === 'queued' || latest.status === 'running';
              const hasMatchingPreview = saved.latest_previews?.[String(index)]?.lyrics === saved.segments[index]?.edited;
              setSelectedIndex(index);
              setPreviewJobs((current) => ({ ...current, [index]: latest }));
              setComparison({
                index,
                mode: 'generated',
                src: hasMatchingPreview ? `/api/projects/${requestedProject}/lines/${index}/preview/generated?t=${Date.now()}` : '',
                autoPlay: false,
              });
              if (isBusy) connectJob(latest.id, requestedProject, index);
              return;
            }
          }
          setSelectedIndex(0);
          setActiveJob(latest);
          if (latest.status === 'queued' || latest.status === 'running') connectJob(latest.id, requestedProject);
        } else {
          setSelectedIndex(0);
        }
      }).catch((cause) => {
        if (!live) return;
        setShowHome(true);
        setWorkspacesError(cause instanceof Error ? cause.message : '无法打开这个工作区。');
        localStorage.removeItem(LOCAL_PROJECT_KEY);
      });
    } else if (requestedProject && requestedType === 'midi') {
      setShowHome(false);
      setWorkspace('midi');
    } else if (requestedProject && requestedType === 'voice') {
      setShowHome(false);
      setWorkspace('voice');
    }
    return () => {
      live = false;
      window.clearInterval(timer);
      window.clearInterval(workspaceTimer);
      eventSources.current.forEach((source) => source.close());
      eventSources.current.clear();
    };
  }, [connectJob, refreshWorkspaces]);

  const setupHasDownloads = Boolean(setupModels?.models.some((model) => model.status === 'downloading' || model.status === 'uploading'));
  useEffect(() => {
    if (!showSettings && !setupHasDownloads) return;
    const timer = window.setInterval(() => {
      void refreshSetupModels().catch(() => undefined);
    }, 1200);
    return () => window.clearInterval(timer);
  }, [showSettings, setupHasDownloads, refreshSetupModels]);

  const saveLyricsQueue = useCallback((): Promise<void> => {
    if (lyricsSaveWorkerRef.current) return lyricsSaveWorkerRef.current;

    const worker = (async () => {
      while (true) {
        const snapshot = latestLyricsDraftRef.current;
        if (!snapshot) return;

        const savedSignature = savedLyricsSignaturesRef.current.get(snapshot.projectId);
        if (snapshot.signature === savedSignature) {
          if (latestLyricsDraftRef.current?.signature === snapshot.signature) {
            setDraftSaveStatus('saved');
            setDraftSaveError('');
          }
          return;
        }
        if (failedLyricsSignatureRef.current === snapshot.signature) {
          throw new Error(draftSaveError || '歌词保存失败，请重试。');
        }

        if (latestLyricsDraftRef.current?.projectId === snapshot.projectId) {
          setDraftSaveStatus('saving');
          setDraftSaveError('');
        }
        let result: Awaited<ReturnType<typeof api.saveLyricsDraft>>;
        try {
          result = await api.saveLyricsDraft(
            snapshot.projectId,
            snapshot.lyrics,
            snapshot.originals,
            snapshot.voiceReferenceIndices,
            snapshot.revision,
          );
          if (result.status !== 'saved') {
            throw new Error('检测到另一份更新的歌词保存版本。请刷新工作区后继续。');
          }
        } catch (cause) {
          failedLyricsSignatureRef.current = snapshot.signature;
          if (latestLyricsDraftRef.current?.signature === snapshot.signature) {
            setDraftSaveStatus('error');
            setDraftSaveError(cause instanceof Error ? cause.message : '歌词保存失败。');
          }
          throw cause;
        }

        savedLyricsSignaturesRef.current.set(snapshot.projectId, snapshot.signature);
        if (result.final_invalidated) {
          setProject((current) => current?.id === snapshot.projectId
            ? { ...current, last_generation: null, vocal_draft: null, voice_conversion: null, latest_previews: {} }
            : current);
        }
        if (latestLyricsDraftRef.current?.signature === snapshot.signature) {
          localStorage.removeItem(lyricsDraftKey(snapshot.projectId));
          localStorage.removeItem(originalLyricsDraftKey(snapshot.projectId));
          localStorage.removeItem(voiceReferenceDraftKey(snapshot.projectId));
          setDraftSaveStatus('saved');
          setDraftSaveError('');
          return;
        }
      }
    })();

    let queuedWorker: Promise<void>;
    queuedWorker = worker.finally(() => {
      if (lyricsSaveWorkerRef.current === queuedWorker) lyricsSaveWorkerRef.current = null;
      const latest = latestLyricsDraftRef.current;
      if (
        latest &&
        savedLyricsSignaturesRef.current.get(latest.projectId) !== latest.signature &&
        failedLyricsSignatureRef.current !== latest.signature
      ) {
        queueMicrotask(() => { void saveLyricsQueue().catch(() => undefined); });
      }
    });
    lyricsSaveWorkerRef.current = queuedWorker;
    return queuedWorker;
  }, [draftSaveError]);
  saveLyricsQueueRef.current = saveLyricsQueue;

  useEffect(() => {
    if (!project) return;
    try {
      localStorage.setItem(
        lyricsDraftKey(project.id),
        JSON.stringify(project.segments.map((line) => line.edited)),
      );
      localStorage.setItem(
        originalLyricsDraftKey(project.id),
        JSON.stringify(project.segments.map((line) => line.original)),
      );
      localStorage.setItem(
        voiceReferenceDraftKey(project.id),
        JSON.stringify(project.segments.map((line) => line.voice_reference_index ?? null)),
      );
    } catch {
      // The project remains usable when browser storage is unavailable/full.
    }
  }, [project?.id, project?.segments]);

  useEffect(() => {
    if (!project || project.status !== 'ready') return;
    const lyrics = project.segments.map((line) => line.edited);
    const originals = project.segments.map((line) => line.original);
    const voiceReferenceIndices = project.segments.map((line) => line.voice_reference_index ?? null);
    const signature = JSON.stringify([project.id, lyrics, originals, voiceReferenceIndices]);
    if (latestLyricsDraftRef.current?.projectId === project.id && latestLyricsDraftRef.current.signature === signature) return;

    const revision = Math.max(
      Date.now() * 1000 + Math.floor(Math.random() * 1000),
      lyricsRevisionRef.current + 1,
    );
    lyricsRevisionRef.current = revision;
    latestLyricsDraftRef.current = { projectId: project.id, lyrics, originals, voiceReferenceIndices, signature, revision };
    if (failedLyricsSignatureRef.current !== signature) failedLyricsSignatureRef.current = null;
    void saveLyricsQueue().catch(() => undefined);
  }, [project?.id, project?.segments, project?.status, saveLyricsQueue]);

  useEffect(() => {
    if (!project) return;
    const settings = project.render_settings;
    setSteps(settings?.steps ?? 32);
    setPitchShift(settings?.pitch_shift ?? 0);
    setAccompanimentVolumePercent(
      settings?.accompaniment_volume_percent
      ?? settings?.suggested_accompaniment_volume_percent
      ?? 100,
    );
    setUseFullSongAccompaniment(settings?.use_full_song_accompaniment ?? false);
    setNormalizeVocals(settings?.normalize_vocals ?? true);
    setTargetVocalLufs(settings?.target_lufs ?? -18);
    setDenoiseStrength(settings?.denoise_strength ?? 0);
  }, [project?.id, project?.singing_engine]);

  useEffect(() => {
    const saveOnPageHide = () => {
      const snapshot = latestLyricsDraftRef.current;
      if (!snapshot || savedLyricsSignaturesRef.current.get(snapshot.projectId) === snapshot.signature) return;
      void api.saveLyricsDraft(snapshot.projectId, snapshot.lyrics, snapshot.originals, snapshot.voiceReferenceIndices, snapshot.revision, true).catch(() => undefined);
    };
    window.addEventListener('pagehide', saveOnPageHide);
    return () => window.removeEventListener('pagehide', saveOnPageHide);
  }, []);

  const changedCount = project?.segments.filter((line) => line.original.trim() !== line.edited.trim()).length ?? 0;
  const renderCount = project?.segments.filter((line) => line.edited.trim()).length ?? 0;
  const exportOriginalLyrics = () => {
    if (!project || project.segments.length === 0) return;
    const lrc = project.segments
      .map((line) => `[${formatLrcTimestamp(line.start)}]${line.original ?? ''}`)
      .join('\r\n');
    const file = new Blob([`${lrc}\r\n`], { type: 'text/plain;charset=utf-8' });
    const url = URL.createObjectURL(file);
    const link = document.createElement('a');
    link.href = url;
    link.download = `${safeDownloadName(project.title || 'Song of Theseus')}-原词.lrc`;
    document.body.appendChild(link);
    link.click();
    link.remove();
    window.setTimeout(() => URL.revokeObjectURL(url), 1000);
  };
  const selectedLine = project?.segments[selectedIndex];
  const generationBusy = activeJob?.kind === 'generate_song' && (activeJob.status === 'queued' || activeJob.status === 'running');
  const vocalPostprocessBusy = activeJob?.kind === 'postprocess_vocals' && (activeJob.status === 'queued' || activeJob.status === 'running');
  const voiceConversionBusy = activeJob?.kind === 'voice_conversion' && (activeJob.status === 'queued' || activeJob.status === 'running');
  const previewBusy = Object.values(previewJobs).some((job) => job.status === 'queued' || job.status === 'running');
  const timingLocked = switching || timingSaving || project?.status !== 'ready' || generationBusy || vocalPostprocessBusy || voiceConversionBusy || vocalMixBusy || previewBusy;
  const renderLocked = timingLocked || lineMutationSaving || draftSaveStatus === 'error';

  const switchEngine = async (engine: SingingEngine) => {
    if (!project || renderLocked) return;
    setSwitching(true);
    setError('');
    try {
      await saveLyricsQueue();
      const next = await api.selectEngine(project, engine);
      setComparison(null);
      setActiveJob(null);
      setPreviewJobs({});
      setReusable(null);
      setProject(current => current?.id === next.id ? { ...next, segments: current.segments } : current);
      flow.go('edit');
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : '切换歌声引擎失败。');
      void refreshSetupModels().catch(() => undefined);
    } finally {
      setSwitching(false);
    }
  };
  const pendingCount = reusable ? Math.max(0, renderCount - reusable.size) : null;

  useEffect(() => {
    setReusable(null);
    if (!project || project.status !== 'ready' || draftSaveStatus !== 'saved' || generationBusy || previewBusy || timingSaving) return;
    let live = true;
    const timer = window.setTimeout(() => {
      void api.renderPlan(project.id, steps, pitchShift)
        .then(({ reusable }) => { if (live) setReusable(new Set(reusable)); })
        .catch(() => { if (live) setReusable(null); });
    }, 180);
    return () => { live = false; window.clearTimeout(timer); };
  }, [project?.id, project?.singing_engine, project?.status, project?.segments, steps, pitchShift, draftSaveStatus, generationBusy, previewBusy, timingSaving]);

  const startNewProject = () => {
    setShowHome(false);
    setWorkspace('rewrite');
    window.history.replaceState(null, '', '/');
    localStorage.removeItem(LOCAL_PROJECT_KEY);
    setProject(null);
    setActiveJob(null);
    setComparison(null);
    setAudioFile(null);
    setLrcFile(null);
    setLrcText('');
    setError('');
    setToast('');
  };

  const startNewMidiProject = () => {
    setShowHome(false);
    setWorkspace('midi');
    setInitialMidiProjectId(null);
    window.history.replaceState(null, '', '/');
    localStorage.removeItem('yingstudio:last-midi-project');
    setProject(null);
    setActiveJob(null);
    setError('');
    setToast('');
  };

  const startNewVoiceProject = () => {
    setShowHome(false);
    setWorkspace('voice');
    setInitialVoiceProjectId(null);
    window.history.replaceState(null, '', '/');
    setError('');
    setToast('');
  };

  const goHome = () => {
    setShowHome(true);
    setWorkspace('rewrite');
    window.history.pushState(null, '', '/');
    void refreshWorkspaces();
  };

  const onUpload = async () => {
    if (!audioFile) {
      setError('先选择要改唱的原曲。');
      return;
    }
    if (!lrcFile && !lrcText.trim() && !autoTranscribe) {
      setError('请上传 LRC、粘贴带时间戳的歌词，或启用本地自动识别。');
      return;
    }
    setError('');
    setUploadProgress(0);
    try {
      const created = await uploadProject(audioFile, lrcFile, lrcText, autoTranscribe, setUploadProgress);
      localStorage.setItem(LOCAL_PROJECT_KEY, created.project_id);
      setShowHome(false);
      window.history.replaceState(null, '', `/?project=${encodeURIComponent(created.project_id)}&type=rewrite`);
      const next = await api.project(created.project_id);
      setProject(next);
      setSelectedIndex(0);
      setActiveJob(null);
      setUploadProgress(null);
      connectJob(created.job_id, created.project_id);
      setToast('工作区已创建，人声分离已进入后台队列。');
    } catch (cause) {
      setUploadProgress(null);
      setError(cause instanceof Error ? cause.message : '上传失败。');
    }
  };

  const setLineText = (index: number, value: string) => {
    setProject((current) => {
      if (!current) return current;
      const segments = current.segments.map((line, lineIndex) => lineIndex === index ? { ...line, edited: value } : line);
      return { ...current, segments };
    });
  };

  const setOriginalLineText = (index: number, value: string) => {
    setProject((current) => {
      if (!current) return current;
      const segments = current.segments.map((line, lineIndex) => {
        if (lineIndex !== index) return line;
        const followsOriginal = line.edited.trim() === line.original.trim();
        return { ...line, original: value, edited: followsOriginal ? value : line.edited };
      });
      return { ...current, segments };
    });
  };

  const setLineVoiceReference = (index: number, referenceIndex: number | null) => {
    setProject((current) => {
      if (!current) return current;
      const segments = current.segments.map((line, lineIndex) => lineIndex === index
        ? { ...line, voice_reference_index: referenceIndex }
        : line);
      return { ...current, segments };
    });
  };

  const commitLineTime = async (index: number, edge: 'start' | 'end', value: string) => {
    if (!project) return;
    const id = project.id;
    const key = timingDraftKey(id, index, edge);
    const clearDraft = () => setTimingDrafts((current) => {
      const next = { ...current };
      delete next[key];
      return next;
    });
    const nextTime = parseLrcTimestamp(value);
    if (nextTime === null || nextTime < 0 || nextTime > project.duration) {
      setError('时间格式应为 分:秒.百分秒，例如 01:23.45。');
      clearDraft();
      return;
    }
    if (timingLocked) {
      setError('请等当前试听或整曲任务完成后再调整时间戳。');
      clearDraft();
      return;
    }

    const starts = project.segments.map((line) => line.start);
    const ends = project.segments.map((line) => line.end);
    if (edge === 'start') {
      starts[index] = nextTime;
      // Editing an onset should not shift the next phrase's onset as well.
      if (index > 0 && ends[index - 1] > nextTime) ends[index - 1] = nextTime;
    } else {
      ends[index] = nextTime;
      if (index + 1 < starts.length && starts[index + 1] < nextTime) {
        starts[index + 1] = nextTime;
      }
    }
    const invalid = starts.some((start, lineIndex) =>
      start < 0 || (lineIndex > 0 && start - starts[lineIndex - 1] < 0.3) || ends[lineIndex] - start < 0.3,
    ) || ends.some((end, lineIndex) =>
      end > project.duration || (lineIndex + 1 < starts.length && end > starts[lineIndex + 1] + 0.01),
    );
    if (invalid) {
      setError('每句至少保留 0.30 秒；相邻句不能重叠。若邻句剩余时长不足，请缩小调整幅度。');
      clearDraft();
      return;
    }
    if (
      Math.abs(starts[index] - project.segments[index].start) < 0.005 &&
      Math.abs(ends[index] - project.segments[index].end) < 0.005
    ) {
      clearDraft();
      return;
    }

    setError('');
    setTimingSaving(true);
    try {
      await saveLyricsQueue();
      const saved = await api.updateTimings(id, starts, ends);
      setProject((current) => {
        if (!current || current.id !== id) return current;
        const latestPreviews = { ...current.latest_previews };
        for (const invalidatedIndex of saved.invalidated_preview_indices) delete latestPreviews[invalidatedIndex];
        const segments = current.segments.map((line, lineIndex) => ({
          ...line,
          start: saved.starts[lineIndex],
          end: saved.ends[lineIndex],
        }));
        return {
          ...current,
          segments,
          latest_previews: latestPreviews,
          last_generation: saved.final_invalidated ? null : current.last_generation,
          vocal_draft: saved.final_invalidated ? null : current.vocal_draft,
          voice_conversion: saved.final_invalidated ? null : current.voice_conversion,
        };
      });
      if (saved.invalidated_preview_indices.includes(selectedIndex)) setComparison(null);
      const adjustedNeighbor = saved.changed_indices?.some((lineIndex) => lineIndex !== index);
      const timingMessage = adjustedNeighbor
        ? '时间已保存，并自动调整了相邻句边界。'
        : '句子起止时间已保存。';
      setToast(saved.final_invalidated ? `${timingMessage}重新拼接时只补唱受影响的句子。` : timingMessage);
      window.setTimeout(() => setToast(''), 4200);
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : '时间戳保存失败。');
    } finally {
      setTimingSaving(false);
      clearDraft();
    }
  };

  const persistLyricsLines = async (lines: Project['segments'], selectedAfterSave: number, message: string) => {
    if (!project) return;
    if (timingLocked || lineMutationSaving) {
      setError('请等当前试听或整曲任务结束后再增删歌词行。');
      return;
    }
    const id = project.id;
    setError('');
    setLineMutationSaving(true);
    try {
      await saveLyricsQueue();
      const segmentKey = (line: Project['segments'][number]) => `${line.start.toFixed(3)}:${line.end.toFixed(3)}`;
      const nextIndexByKey = new Map(lines.map((line, index) => [segmentKey(line), index]));
      const oldIndexByKey = new Map(project.segments.map((line, index) => [segmentKey(line), index]));
      const remappedLines = lines.map((line) => {
        const oldIndex = oldIndexByKey.get(segmentKey(line));
        if (oldIndex === undefined) return { ...line, voice_reference_index: null };
        const oldReferenceIndex = line.voice_reference_index ?? null;
        if (oldReferenceIndex === null) return { ...line, voice_reference_index: null };
        const sourceLine = project.segments[oldReferenceIndex];
        const nextReferenceIndex = sourceLine ? nextIndexByKey.get(segmentKey(sourceLine)) : undefined;
        return { ...line, voice_reference_index: nextReferenceIndex ?? null };
      });
      const saved = await api.updateLyricsLines(id, remappedLines);
      localStorage.setItem(lyricsDraftKey(id), JSON.stringify(saved.segments.map((line) => line.edited)));
      localStorage.setItem(originalLyricsDraftKey(id), JSON.stringify(saved.segments.map((line) => line.original)));
      localStorage.setItem(voiceReferenceDraftKey(id), JSON.stringify(saved.segments.map((line) => line.voice_reference_index ?? null)));
      setProject((current) => current?.id === id ? {
        ...current,
        segments: saved.segments,
        latest_previews: {},
        last_generation: null,
        vocal_draft: null,
        voice_conversion: null,
      } : current);
      setTimingDrafts({});
      setPreviewJobs({});
      setComparison(null);
      setActiveJob(null);
      setSelectedIndex(saved.segments.length ? Math.max(0, Math.min(selectedAfterSave, saved.segments.length - 1)) : 0);
      setShowAddLine(false);
      setToast(saved.final_invalidated ? `${message}重新拼接时会复用未变的唱句。` : message);
      window.setTimeout(() => setToast(''), 4200);
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : '歌词行保存失败。');
    } finally {
      setLineMutationSaving(false);
    }
  };

  const beginAddLine = () => {
    if (!project) return;
    const gaps: { start: number; end: number }[] = [];
    let cursor = 0;
    for (const line of [...project.segments].sort((a, b) => a.start - b.start)) {
      if (line.start - cursor >= 0.3) gaps.push({ start: cursor, end: line.start });
      cursor = Math.max(cursor, line.end);
    }
    if (project.duration - cursor >= 0.3) gaps.push({ start: cursor, end: project.duration });
    const anchor = project.segments[selectedIndex]?.end ?? 0;
    const gap = gaps.find((item) => item.start >= anchor) ?? gaps.find((item) => item.end <= anchor) ?? gaps[0];
    if (!gap) {
      setError('当前歌词之间没有可用空档。请先调整现有歌词行的时间，为新行腾出至少 0.30 秒。');
      return;
    }
    const start = gap.start;
    const end = Math.min(gap.end, start + Math.min(3, gap.end - gap.start));
    setNewLineText('');
    setNewLineStart(formatLrcTimestamp(start));
    setNewLineEnd(formatLrcTimestamp(end));
    setShowAddLine(true);
  };

  const addLyricsLine = async () => {
    if (!project) return;
    const text = newLineText.trim();
    const start = parseLrcTimestamp(newLineStart);
    const end = parseLrcTimestamp(newLineEnd);
    if (!text) {
      setError('请填写新歌词行的文字。');
      return;
    }
    if (start === null || end === null || start < 0 || end > project.duration || end - start < 0.3) {
      setError('请填写有效的起止时间，片段至少 0.30 秒且不能超出音频时长。');
      return;
    }
    const added = { start, end, original: '', edited: text };
    const lines = [...project.segments, added].sort((a, b) => a.start - b.start);
    if (lines.some((line, index) => index > 0 && line.start < lines[index - 1].end - 0.01)) {
      setError('新歌词的时间与现有行重叠。请调整起止时间，或先编辑已有行腾出空档。');
      return;
    }
    const addedIndex = lines.indexOf(added);
    await persistLyricsLines(lines, addedIndex, '歌词行已添加。');
  };

  const deleteLyricsLine = async (index: number) => {
    if (!project) return;
    const line = project.segments[index];
    const accepted = window.confirm(`删除第 ${index + 1} 行「${line.edited || line.original}」？这不会删除原曲音频。`);
    if (!accepted) return;
    const lines = project.segments.filter((_, lineIndex) => lineIndex !== index);
    await persistLyricsLines(lines, Math.max(0, index - 1), '歌词行已删除。');
  };

  const playOriginal = (index: number) => {
    if (!project) return;
    setSelectedIndex(index);
    setComparison({
      index,
      mode: 'original',
      src: `/api/projects/${project.id}/lines/${index}/preview/original?t=${Date.now()}`,
      autoPlay: true,
    });
  };

  const requestLinePreview = async (index: number) => {
    if (!project) return;
    const line = project.segments[index];
    if (!line.edited.trim()) {
      setError('重唱歌词不能为空。');
      return;
    }
    setError('');
    setSelectedIndex(index);
    try {
      await saveLyricsQueue();
      const result = await api.preview(project.id, index, line.edited, steps, pitchShift, project.singing_engine);
      setPreviewJobs((current) => ({ ...current, [index]: { id: result.job_id, project_id: project.id, parent_id: null, kind: 'preview', status: 'queued', progress: 0, label: '进入试听队列', error: null, result: null, created_at: new Date().toISOString(), updated_at: new Date().toISOString() } }));
      setComparison({ index, mode: 'generated', src: '', autoPlay: true });
      connectJob(result.job_id, project.id, index);
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : '试听任务提交失败。');
    }
  };

  const startGeneration = async (forceRegenerate = false) => {
    if (!project || renderLocked) return;
    setError('');
    try {
      await saveLyricsQueue();
      const latestDraft = latestLyricsDraftRef.current;
      const result = await api.generate(
        project.id,
        project.segments.map((line, index) => ({
          index,
          text: latestDraft?.projectId === project.id ? latestDraft.lyrics[index] : line.edited,
        })),
        steps,
        pitchShift,
        accompanimentVolumePercent,
        normalizeVocals,
        targetVocalLufs,
        denoiseStrength,
        forceRegenerate,
        project.singing_engine,
      );
      setProject((current) => current?.id === project.id
        ? { ...current, vocal_draft: null, last_generation: null, voice_conversion: null }
        : current);
      const summary = result.changed_lines ? `待重唱 ${result.changed_lines} 句 · 复用 ${result.reused_lines} 句` : `直接拼接 ${result.total_lines} 句`;
      setActiveJob({ id: result.job_id, project_id: project.id, parent_id: null, kind: 'generate_song', status: 'queued', progress: 0, label: summary, error: null, result: null, line_count: result.changed_lines, lines_done: 0, created_at: new Date().toISOString(), updated_at: new Date().toISOString() });
      connectJob(result.job_id, project.id);
      setToast(summary);
      window.setTimeout(() => setToast(''), 4200);
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : '整曲任务提交失败。');
    }
  };

  const reprocessVocalDraft = async () => {
    if (!project?.vocal_draft || vocalPostprocessBusy) return;
    setError('');
    try {
      const result = await api.postprocessVocalDraft(
        project.id,
        normalizeVocals,
        targetVocalLufs,
        denoiseStrength,
      );
      const queued: Job = {
        id: result.job_id,
        project_id: project.id,
        parent_id: null,
        kind: 'postprocess_vocals',
        status: 'queued',
        progress: 0,
        label: '等待改词人声后处理',
        error: null,
        result: null,
        created_at: new Date().toISOString(),
        updated_at: new Date().toISOString(),
      };
      setActiveJob(queued);
      connectJob(result.job_id, project.id);
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : '改词人声后处理任务提交失败。');
    }
  };

  const mixVocalDraft = async (useConverted = false) => {
    if (!project || (!project.vocal_draft && !(useConverted && project.voice_conversion)) || vocalMixBusy || generationBusy || vocalPostprocessBusy) return;
    setError('');
    setVocalMixBusy(true);
    try {
      const result = await api.mixVocalDraft(project.id, accompanimentVolumePercent, useConverted, useFullSongAccompaniment);
      setProject((current) => current?.id === project.id
        ? { ...current, last_generation: result.last_generation }
        : current);
      setToast('已将试听的人声版合成到伴奏。');
      window.setTimeout(() => setToast(''), 4200);
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : '合成到伴奏失败。');
    } finally {
      setVocalMixBusy(false);
    }
  };

  const connectVoiceJob = (jobId: string) => {
    if (!project) return;
    setActiveJob({ id: jobId, project_id: project.id, parent_id: null, kind: 'voice_conversion', status: 'queued', progress: 0, label: '等待人声转换', error: null, result: null, created_at: new Date().toISOString(), updated_at: new Date().toISOString() });
    connectJob(jobId, project.id);
  };

  const retryLyricsSave = () => {
    failedLyricsSignatureRef.current = null;
    setDraftSaveError('');
    setDraftSaveStatus('saving');
    void saveLyricsQueue().catch(() => undefined);
  };

  const cancelGeneration = async () => {
    if (!activeJob) return;
    try {
      const next = await api.cancel(activeJob.id);
      setActiveJob(next);
      setToast('已提交停止请求；正在运行的句子会安全结束后停止。');
      window.setTimeout(() => setToast(''), 4200);
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : '无法取消任务。');
    }
  };

  const onDrop = (event: React.DragEvent<HTMLDivElement>) => {
    event.preventDefault();
    setIsDragging(false);
    const file = event.dataTransfer.files[0];
    if (file) setAudioFile(file);
  };

  const closeSettings = () => {
    setShowSettings(false);
    localStorage.setItem(SETUP_DISMISSED_KEY, '1');
  };

  const previewJob = selectedIndex in previewJobs ? previewJobs[selectedIndex] : undefined;
  const hasGeneratedSong = Boolean(project?.last_generation);
  const hasVocalDraft = Boolean(project?.vocal_draft && !project.legacy_voice);
  const needsVocalRebuild = hasVocalDraft && !project?.vocal_draft?.generated_only;
  const vocalPostprocessSettingsChanged = Boolean(project?.vocal_draft && !project.legacy_voice && (
    needsVocalRebuild
    || project.vocal_draft.normalize_vocals !== normalizeVocals
    || (normalizeVocals && project.vocal_draft.target_lufs !== targetVocalLufs)
    || project.vocal_draft.denoise_strength !== denoiseStrength
  ));
  const canContinue = !project?.legacy_voice && !vocalPostprocessSettingsChanged &&
    (hasVocalDraft || project?.segments.length === 0);

  return (
    <div className="studio-shell">
      <aside className={`rail ${collapsed ? 'rail-collapsed' : ''}`}>
        <div className="brand-lockup">
          <div className="brand-mark"><AudioLines size={22} strokeWidth={2.2} /></div>
          {!collapsed && <div className="brand-copy"><strong>SONG <span>OF THESEUS</span></strong><small>LOCAL VOCAL LAB</small></div>}
          <button className="icon-button rail-toggle" onClick={() => setCollapsed((value) => !value)} aria-label="折叠导航"><ChevronDown size={15} /></button>
        </div>

        {!collapsed && <>
          <div className="rail-section-label">工作区</div>
          <button className={`nav-item ${showHome ? 'nav-active' : ''}`} onClick={goHome}><Home size={17} /><span>工作区首页</span>{showHome && <span className="nav-dot" />}</button>
          <button className={`nav-item ${!showHome && workspace === 'rewrite' ? 'nav-active' : ''}`} onClick={() => { setWorkspace('rewrite'); setShowHome(false); }}><Music2 size={17} /><span>逐句改唱</span>{!showHome && workspace === 'rewrite' && <span className="nav-dot" />}</button>
          <button className={`nav-item ${!showHome && workspace === 'midi' ? 'nav-active' : ''}`} onClick={() => { setWorkspace('midi'); setShowHome(false); }}><FileMusic size={17} /><span>MIDI 填词</span>{!showHome && workspace === 'midi' && <span className="nav-dot" />}</button>
          <button className={`nav-item ${!showHome && workspace === 'voice' ? 'nav-active' : ''}`} onClick={() => { setWorkspace('voice'); setShowHome(false); }}><Mic2 size={17} /><span>人声转换</span>{!showHome && workspace === 'voice' && <span className="nav-dot" />}</button>
            <button className="nav-item" onClick={() => setShowVoiceManager(true)}><Mic2 size={17} /><span>换声歌手库</span></button>

          <div className="rail-section-label rail-gap">本地引擎</div>
          <div className="gpu-card">
            <div className="gpu-top"><span className="engine-pulse"><span /></span><span>GPU ENGINE</span><span className="engine-state">{health?.online ? 'ONLINE' : 'CONNECTING'}</span></div>
            <div className="gpu-name"><Cpu size={17} />{health?.gpu_name || '正在连接本地服务'}</div>
            <div className="gpu-stats"><span>设备</span><b>{health?.device?.toUpperCase() || '—'}</b></div>
            <div className="gpu-bar"><span style={{ width: `${health?.gpu_total_gib && health.gpu_free_gib !== null ? Math.max(5, (1 - health.gpu_free_gib / health.gpu_total_gib) * 100) : 5}%` }} /></div>
            <div className="gpu-foot"><span>显存占用</span><span>{health?.gpu_total_gib && health.gpu_free_gib !== null ? `${(health.gpu_total_gib - health.gpu_free_gib).toFixed(1)} / ${health.gpu_total_gib} GB` : '等待采样'}</span></div>
          </div>

          <div className="rail-bottom">
            <button className="nav-item settings-nav-item" onClick={openSettings}><Settings2 size={17} /><span>设置与模型</span>{setupModels && !setupModels.ready && <i aria-label="模型待安装" />}</button>
            <div className="rail-version"><span className="version-wave"><AudioLines size={14} /></span><div><b>Song of Theseus</b><small>LOCAL SINGING WORKSTATION</small></div></div>
          </div>
        </>}
        {collapsed && <div className="collapsed-nav"><button className={`nav-item ${showHome ? 'nav-active' : ''}`} aria-label="工作区首页" onClick={goHome}><Home size={18} /></button><button className={`nav-item ${!showHome && workspace === 'rewrite' ? 'nav-active' : ''}`} aria-label="逐句改唱" onClick={() => { setWorkspace('rewrite'); setShowHome(false); }}><Music2 size={18} /></button><button className={`nav-item ${!showHome && workspace === 'midi' ? 'nav-active' : ''}`} aria-label="MIDI 填词" onClick={() => { setWorkspace('midi'); setShowHome(false); }}><FileMusic size={18} /></button><button className={`nav-item ${!showHome && workspace === 'voice' ? 'nav-active' : ''}`} aria-label="人声转换" onClick={() => { setWorkspace('voice'); setShowHome(false); }}><Mic2 size={18} /></button><button className="nav-item" aria-label="换声歌手库" onClick={() => setShowVoiceManager(true)}><Mic2 size={18} /></button><button className="nav-item" aria-label="设置与模型" onClick={openSettings}><Settings2 size={18} />{setupModels && !setupModels.ready && <i />}</button></div>}
      </aside>

      <main className="main-area">
        <header className="topbar">
          <div className="topbar-leading"><button className="home-shortcut" onClick={goHome} aria-label="返回工作区首页"><Home size={14} /></button><div className="breadcrumb"><span>SONG OF THESEUS</span><ChevronRight size={13} /><b>{showHome ? '工作区中心' : workspace === 'midi' ? 'MIDI 填词' : workspace === 'voice' ? '人声转换' : '逐句改唱'}</b></div></div>
          <div className="topbar-right"><span className="local-badge"><span />本地运行 · Powered by Stability AI</span><span className="top-divider" /><span className="build-badge">V1.0 <Sparkles size={12} /></span></div>
        </header>

        <div className="content-wrap">
          {showHome ? <WorkspaceHome workspaces={workspaces} loading={workspacesLoading} error={workspacesError} onRefresh={() => void refreshWorkspaces()} onNewRewrite={startNewProject} onNewMidi={startNewMidiProject} onNewVoice={startNewVoiceProject} onOpen={openWorkspace} onRename={(item) => void renameWorkspace(item)} onDuplicate={(item) => void duplicateWorkspace(item.id)} duplicatingId={duplicatingWorkspaceId} onDelete={(item) => void deleteWorkspace(item)} /> : workspace === 'voice' ? <VoiceStudio initialProjectId={initialVoiceProjectId} voiceRefresh={voiceRefresh} onManage={() => setShowVoiceManager(true)} onCreated={setInitialVoiceProjectId} /> : workspace === 'midi' ? <MidiStudio setup={setupModels} onSetup={openSettings} onOpenVoiceManager={() => setShowVoiceManager(true)} voiceRefresh={voiceRefresh} initialProjectId={initialMidiProjectId} /> : <>
          {(!project || project.status === 'failed') && <section className="page-hero">
            <div>
              <div className="eyebrow"><span className="eyebrow-line" />SING IT YOUR WAY <span className="eyebrow-mono">/ 逐句重构</span></div>
              <h1>让每一句，<em>重新开口。</em></h1>
              <p>上传原曲校对歌词，用原唱音色重唱。需要不同音色时，再用 So-VITS-SVC 换声。</p>
            </div>
            <div className="hero-art" aria-hidden="true"><div className="hero-ring ring-one" /><div className="hero-ring ring-two" /><div className="hero-core"><AudioLines size={26} /></div><span className="hero-orbit orbit-a" /><span className="hero-orbit orbit-b" /><span className="hero-orbit orbit-c" /></div>
          </section>}

          {error && <div className="alert alert-error"><X size={17} /><span>{error}</span><button onClick={() => setError('')}><X size={15} /></button></div>}
          {toast && <div className="toast"><Check size={16} />{toast}<button onClick={() => setToast('')} aria-label="关闭"><X size={14} /></button></div>}

          {!project || project.status === 'failed' ? (
            <section className="upload-grid">
              <div className="panel upload-panel">
                <div className="panel-heading"><div><div className="step-chip">SOURCE TRACK</div><h2>建立改唱工作区</h2><p>上传原曲后分离人声与伴奏。歌词可以导入，也可以自动识别。</p></div></div>
                <div className={`dropzone ${isDragging ? 'dropzone-active' : ''} ${audioFile ? 'dropzone-loaded' : ''}`} onDragOver={(event) => { event.preventDefault(); setIsDragging(true); }} onDragLeave={() => setIsDragging(false)} onDrop={onDrop} onClick={() => fileInput.current?.click()}>
                  <input ref={fileInput} type="file" accept=".wav,.mp3,.flac,.ogg,audio/*" hidden onChange={(event) => setAudioFile(event.target.files?.[0] || null)} />
                  <div className="drop-icon">{audioFile ? <FileAudio size={22} /> : <Upload size={22} />}</div>
                  <div className="drop-copy"><b>{audioFile ? audioFile.name : '把原曲拖到这里，或点击选择'}</b><span>{audioFile ? `${(audioFile.size / (1024 * 1024)).toFixed(1)} MB · 已就绪` : '支持 WAV / MP3 / FLAC / OGG · 最长 10 分钟'}</span></div>
                  {audioFile ? <button className="file-clear" onClick={(event) => { event.stopPropagation(); setAudioFile(null); }} aria-label="移除音频"><X size={15} /></button> : <span className="drop-shortcut">BROWSE</span>}
                </div>
                <input ref={lrcInput} type="file" accept=".lrc,.txt,text/plain" hidden onChange={(event) => setLrcFile(event.target.files?.[0] || null)} />
                  <div className={`lrc-entry ${lrcFile ? 'lrc-loaded' : ''}`}>
                  <div className="lrc-entry-icon"><FileText size={19} /></div>
                  <div className="lrc-entry-copy"><b>{lrcFile ? lrcFile.name : '时间戳歌词 LRC'}</b><small>{lrcFile ? '文件已选择，上传时会读取' : '有 LRC 就直接使用，也可以让本机识别歌词'}</small></div>
                  <button className="button button-quiet" onClick={() => lrcInput.current?.click()}>{lrcFile ? '更换文件' : '选择文件'}</button>
                  <button className="paste-toggle" onClick={() => setShowLrcPaste((value) => !value)}>{showLrcPaste ? '收起粘贴框' : '粘贴文本'}<ChevronDown size={14} className={showLrcPaste ? 'rotate' : ''} /></button>
                </div>
                {showLrcPaste && <textarea className="lrc-textarea" value={lrcText} onChange={(event) => setLrcText(event.target.value)} placeholder={'[00:12.30]第一句歌词\n[00:15.80]第二句歌词'} rows={6} />}
                <label className="auto-transcribe-option">
                  <input type="checkbox" checked={autoTranscribe} onChange={(event) => setAutoTranscribe(event.target.checked)} />
                  <span className="auto-transcribe-copy"><b>没有 LRC 时自动识别歌词</b><small>Whisper large-v3 · 本机运行 · 歌曲识别需校对</small></span>
                  <span className={`auto-transcribe-state ${autoTranscribe ? 'enabled' : ''}`}>{autoTranscribe ? 'ON' : 'OFF'}</span>
                </label>
                <div className="upload-footer"><div className="privacy-note"><Radio size={14} />所有音频都在这台电脑上处理</div><button className="button button-primary" disabled={uploadProgress !== null} onClick={onUpload}>{uploadProgress !== null ? <><LoaderCircle className="spin" size={16} />上传中 {uploadProgress}%</> : <>创建工作区<ChevronRight size={16} /></>}</button></div>
                {uploadProgress !== null && <div className="upload-progress"><span style={{ width: `${uploadProgress}%` }} /></div>}
              </div>
              <FlowGuide />
            </section>
          ) : (
            <>
              {project.status === 'preparing' && <JobBanner job={activeJob} onCancel={cancelGeneration} />}
              <section className="source-strip panel">
                <div className="source-cover"><div className="cover-orbit" /><AudioLines size={21} /></div>
                <div className="source-title"><span className="micro-label">SOURCE TRACK <span className="source-live"><i /> {project.status === 'ready' ? 'READY' : 'PREPARING'}</span></span><b>{project.title || '原曲与分离人声'}</b><small>{formatClock(project.duration)} · {project.segments.length} 句歌词 · 原唱音色</small></div>
                <div className="source-audio source-audio-main"><span>原曲</span><AudioPlayer src={projectAsset(project.id, 'original')} durationHint={project.duration} label="原曲" variant="source" /></div>
                {project.status === 'ready' && <div className="source-audio source-audio-vocal"><span>原唱人声</span><AudioPlayer src={projectAsset(project.id, 'vocals')} durationHint={project.duration} label="原唱人声" variant="source" /></div>}
                <button className="button button-quiet reset-button" onClick={() => void duplicateWorkspace(project.id)} disabled={project.status !== 'ready' || generationBusy || vocalPostprocessBusy || vocalMixBusy || previewBusy || lineMutationSaving || timingSaving || duplicatingWorkspaceId === project.id} title="复制当前工程，沿用原曲、时间轴和原唱词"><Copy size={14} />{duplicatingWorkspaceId === project.id ? '复制中' : '复制项目'}</button>
                <button className="button button-quiet" onClick={startNewProject}><Plus size={15} />新建</button>
              </section>

              {project.status !== 'ready' ? (
                <section className="panel waiting-panel"><div className="waiting-icon"><LoaderCircle size={22} className="spin" /></div><div><b>正在准备音轨</b><p>{activeJob?.label || '任务已进入本地队列，页面仍可继续浏览。'}</p></div><JobMeter job={activeJob} /></section>
              ) : (
                <>
                  <EnginePicker current={project.singing_engine} setup={setupModels} onSetup={openSettings}
                    busy={renderLocked} switching={switching} onSelect={switchEngine} />
                  <StudioFlow mode="rewrite" flow={flow} count={project.segments.length} ready={canContinue && hasVocalDraft}
                    voice={project.voice_conversion?.voice_name} mixed={hasGeneratedSong} />
                  {project.legacy_voice && <div className="studio-notice">此工程曾用外部歌手生成。旧成品仍可下载，重新生成将使用原曲人声。</div>}
                    {activeJob && activeJob.status !== 'succeeded' && ['generate_song', 'postprocess_vocals', 'voice_conversion'].includes(activeJob.kind) && <JobBanner job={activeJob} onCancel={cancelGeneration} />}
                  <div className="studio-stage" hidden={flow.stage !== 'edit'}>
                <section className="edit-layout">
                  <div className="edit-main">
                    <div className="panel timeline-panel">
                      <div className="timeline-topline"><div><div className="step-chip">01 <span>EDIT & LISTEN</span></div><h2>逐句校对与改词</h2><p>在「原」行校对原唱，在「新」行填写要唱的内容。</p><p className="timing-note">可分别调整起止时间，重叠时会同步修正相邻边界。</p>{project.lyrics_source?.startsWith('whisper-') && <p className="transcription-note"><Sparkles size={11} />歌词来自本机识别。</p>}</div><div className="edit-count"><b>{changedCount.toString().padStart(2, '0')}</b><span>句已修改</span></div></div>
                      <div className="timeline-tools"><div className="timeline-legend"><span className="legend-original"><i />原始歌词</span><span className="legend-edited"><i />改写歌词</span></div><div className="timeline-tools-right"><div className={`draft-save-status ${draftSaveStatus}`} aria-live="polite" title={draftSaveError || '歌词逐字保存到本机'}>{draftSaveStatus === 'saving' ? <LoaderCircle size={12} className="spin" /> : draftSaveStatus === 'error' ? <X size={12} /> : <Check size={12} />}<span>{draftSaveStatus === 'saving' ? '正在保存' : draftSaveStatus === 'error' ? '保存失败' : '已保存'}</span>{draftSaveStatus === 'error' && <button onClick={retryLyricsSave}>重试</button>}</div><div className="timeline-count">{project.segments.length} LINES <span>·</span> 排序按时间戳</div><button className="button button-quiet export-lrc-button" onClick={exportOriginalLyrics} disabled={project.status !== 'ready' || project.segments.length === 0} title="导出当前原词和起唱时间"><Download size={12} />导出原词 LRC</button><button className="add-line-trigger" onClick={beginAddLine} disabled={timingLocked || lineMutationSaving || project.segments.length >= 1000}><Plus size={13} />添加歌词行</button></div></div>
                      {showAddLine && <form className="add-line-form" onSubmit={(event) => { event.preventDefault(); void addLyricsLine(); }}>
                        <div className="add-line-heading"><b><Plus size={13} />添加一句歌词</b><button type="button" className="icon-button" onClick={() => setShowAddLine(false)} aria-label="取消添加"><X size={14} /></button></div>
                        <div className="add-line-fields">
                          <label>歌词<input value={newLineText} onChange={(event) => setNewLineText(event.target.value)} maxLength={500} placeholder="输入新歌词" disabled={lineMutationSaving} autoFocus /></label>
                          <label>起唱<input value={newLineStart} onChange={(event) => setNewLineStart(event.target.value)} placeholder="00:00.00" disabled={lineMutationSaving || timingLocked} /></label>
                          <label>句尾<input value={newLineEnd} onChange={(event) => setNewLineEnd(event.target.value)} placeholder="00:03.00" disabled={lineMutationSaving || timingLocked} /></label>
                        </div>
                        <div className="add-line-footer"><span>时间格式为 分:秒.百分秒；新行不能与其他歌词时间重叠，最短 0.30 秒。</span><div><button type="button" className="text-button" onClick={() => setShowAddLine(false)}>取消</button><button type="submit" className="button button-primary" disabled={lineMutationSaving || timingLocked}>{lineMutationSaving ? <LoaderCircle size={13} className="spin" /> : <Check size={13} />}保存歌词行</button></div></div>
                      </form>}
                      <div className="line-list" id="line-workspace">
                        {project.segments.map((line, index) => {
                          const edited = line.original.trim() !== line.edited.trim();
                          const lineJob = previewJobs[index];
                          const lineBusy = lineJob?.status === 'queued' || lineJob?.status === 'running';
                          return <div className={`line-row ${selectedIndex === index ? 'line-selected' : ''} ${edited ? 'line-edited' : ''}`} key={`${line.start}-${index}`} onClick={() => setSelectedIndex(index)} onFocus={() => setSelectedIndex(index)}>
                            <div className="line-number">{(index + 1).toString().padStart(2, '0')}
                              {reusable && reusable.size > 0 && line.edited.trim() && <small className={reusable.has(index) ? 'take-ready' : 'take-needed'}>{reusable.has(index) ? '复用' : '待唱'}</small>}
                            </div>
                            <div className="line-time">
                              <input className="line-time-input" type="text" value={timingDrafts[timingDraftKey(project.id, index, 'start')] ?? formatLrcTimestamp(line.start)} onChange={(event) => setTimingDrafts((current) => ({ ...current, [timingDraftKey(project.id, index, 'start')]: event.target.value }))} onBlur={(event) => void commitLineTime(index, 'start', event.currentTarget.value)} onKeyDown={(event) => { if (event.key === 'Enter') event.currentTarget.blur(); }} onClick={(event) => event.stopPropagation()} disabled={timingLocked || lineMutationSaving} title="编辑此句起唱时间；必要时自动调整相邻句边界" aria-label={`第 ${index + 1} 句起唱时间，格式分:秒.百分秒`} />
                              <span>→</span>
                              <input className="line-time-input line-time-end" type="text" value={timingDrafts[timingDraftKey(project.id, index, 'end')] ?? formatLrcTimestamp(line.end)} onChange={(event) => setTimingDrafts((current) => ({ ...current, [timingDraftKey(project.id, index, 'end')]: event.target.value }))} onBlur={(event) => void commitLineTime(index, 'end', event.currentTarget.value)} onKeyDown={(event) => { if (event.key === 'Enter') event.currentTarget.blur(); }} onClick={(event) => event.stopPropagation()} disabled={timingLocked || lineMutationSaving} title="编辑此句句尾；延长时会自动后移下一句起唱点" aria-label={`第 ${index + 1} 句句尾时间，格式分:秒.百分秒`} />
                            </div>
                            <div className="line-content">
                              <div className="line-original"><span title="原唱识别歌词">原</span><input value={line.original} onChange={(event) => setOriginalLineText(index, event.target.value)} onClick={(event) => event.stopPropagation()} maxLength={500} disabled={timingLocked || lineMutationSaving} aria-label={`第 ${index + 1} 句原唱歌词`} placeholder="修正原唱歌词" title="可直接修改识别到的原唱歌词" /><button className="listen-button" onClick={(event) => { event.stopPropagation(); playOriginal(index); }}><Play size={11} fill="currentColor" />听原唱</button></div>
                              <div className="line-edit"><span>新</span><input value={line.edited} onChange={(event) => setLineText(index, event.target.value)} onClick={(event) => event.stopPropagation()} disabled={timingLocked || lineMutationSaving} aria-label={`第 ${index + 1} 句修改后歌词`} placeholder="输入新的歌词" /><button className={`listen-button listen-new ${lineBusy ? 'is-busy' : ''}`} disabled={renderLocked || lineBusy} title="重新生成这句并在完成后播放" onClick={(event) => { event.stopPropagation(); void requestLinePreview(index); }}>{lineBusy ? <LoaderCircle size={12} className="spin" /> : <Play size={11} fill="currentColor" />}{lineBusy ? '生成中' : '替换试听'}</button></div>
                            </div>
                            <div className={`line-state ${edited ? 'state-changed' : ''}`}><span className="line-change-indicator">{edited ? <WandSparkles size={14} /> : <span className="state-dash" />}</span><button className="line-delete-button" onClick={(event) => { event.stopPropagation(); void deleteLyricsLine(index); }} disabled={timingLocked || lineMutationSaving} aria-label={`删除第 ${index + 1} 行歌词`} title="删除歌词行"><Trash2 size={13} /></button></div>
                          </div>;
                        })}
                      </div>
                      <div className="timeline-footer"><span>共 {project.segments.length} 句 · 原唱音色</span><button className="text-button" disabled={timingLocked || lineMutationSaving} onClick={() => { if (!project) return; setProject({ ...project, segments: project.segments.map((line) => ({ ...line, edited: line.original })) }); }}><RefreshCw size={13} />恢复全部原词</button></div>
                    </div>
                  </div>
                  <aside className="inspector">
                    <div className="panel inspector-panel">
                      <div className="inspector-heading"><div><div className="step-chip">LISTEN BACK</div><h3>对比试听</h3></div><span className="headphone-glow"><Headphones size={19} /></span></div>
                      {selectedLine ? <>
                        <div className="selected-line-card"><span className="micro-label">LINE {(selectedIndex + 1).toString().padStart(2, '0')} · {formatClock(selectedLine.start)}—{formatClock(selectedLine.end)}</span><b>{selectedLine.edited || '未填写歌词'}</b><small>原句：{selectedLine.original}</small></div>
                        <div className="compare-switch"><button className={comparison?.mode !== 'generated' ? 'compare-active' : ''} onClick={() => playOriginal(selectedIndex)}><AudioLines size={14} />原唱</button><button className={comparison?.mode === 'generated' ? 'compare-active compare-new' : ''} onClick={() => void requestLinePreview(selectedIndex)} disabled={renderLocked} title="重新生成这句并在完成后播放"><WandSparkles size={14} />替换试听{previewJob?.status === 'running' || previewJob?.status === 'queued' ? <LoaderCircle size={13} className="spin" /> : null}</button></div>
                        <div className="player-card"><div className={`player-art ${comparison?.mode === 'generated' ? 'player-art-new' : ''}`}><div className="player-eq">{Array.from({ length: 20 }, (_, index) => <i key={index} style={{ height: `${12 + ((index * 17 + selectedIndex * 7) % 31)}px` }} />)}</div><span>{comparison?.mode === 'generated' ? 'RE-SUNG TAKE' : 'ORIGINAL TAKE'}</span></div>{comparison?.src ? <AudioPlayer key={comparison.src} src={comparison.src} durationHint={selectedLine.end - selectedLine.start} label={comparison.mode === 'generated' ? '重唱试听' : '原唱试听'} variant="inspector" autoPlay={flow.stage === 'edit' && Boolean(comparison.autoPlay)} /> : <div className="player-wait">{previewJob?.status === 'running' || previewJob?.status === 'queued' ? <><LoaderCircle size={15} className="spin" />{previewJob.label}</> : <>点上方按钮开始试听</>}</div>}</div>
                        <div className="line-reference" onClick={(event) => event.stopPropagation()}>
                          <span><Mic2 size={11} />原唱参考</span>
                          <select
                            value={selectedLine.voice_reference_index == null ? '' : String(selectedLine.voice_reference_index)}
                            onChange={(event) => setLineVoiceReference(selectedIndex, event.target.value === '' ? null : Number(event.target.value))}
                            disabled={timingLocked || lineMutationSaving}
                            aria-label={`第 ${selectedIndex + 1} 句的声纹参考`}
                            title="选择歌曲中任意一条 LRC 歌词对应的原唱片段作为参考"
                          >
                            <option value="">本句原唱</option>
                            {project.segments.map((source, sourceIndex) => source.original.trim() ? (
                              <option key={`${source.start}-${sourceIndex}`} value={sourceIndex}>
                                {`第 ${sourceIndex + 1} 句 · ${formatLrcTimestamp(source.start)} · ${source.original}`}
                              </option>
                            ) : null)}
                          </select>
                        </div>
                        <div className="render-control-group preview-steps"><label htmlFor="preview-step-range"><span>试听与整轨步数</span><b>{steps}<small> / 64</small></b></label><input id="preview-step-range" type="range" min="8" max="64" step="4" value={steps} onChange={(event) => setSteps(Number(event.target.value))} disabled={timingLocked} /><div className="range-captions"><span>更快</span><span>越高越慢，细节计算越多</span><span>更细</span></div></div>
                        <div className="pitch-control">
                          <label htmlFor="pitch-shift-range"><span>重唱旋律移调</span><b>{pitchShift > 0 ? `+${pitchShift}` : pitchShift}<small> 半音</small></b></label>
                          <input id="pitch-shift-range" type="range" min="-12" max="12" step="1" value={pitchShift} onChange={(event) => setPitchShift(Number(event.target.value))} disabled={timingLocked} />
                          <div className="range-captions"><span>−12</span><span>低一个八度可试 +12</span><span>+12</span></div>
                          <small>只调整生成旋律，原曲伴奏不变，试听与整曲共用此设置。</small>
                        </div>
                        <div className="inspector-help"><span className="help-dot">i</span>{comparison?.mode === 'generated' ? '替换试听会重新生成这一句，完成后自动播放。' : '点击原唱后直接播放源文件中的对应句。'}</div>
                        {previewJob && <div className={`preview-status ${previewJob.status}`}><span>{statusLabel(previewJob.status)}</span><small>{previewJob.label}</small>{previewJob.status === 'failed' && <small>{previewJob.error}</small>}</div>}
                      </> : <div className="inspector-empty"><Headphones size={26} /><b>选一句歌词开始试听</b><span>逐句听原唱与重唱的差异</span></div>}
                    </div>
                    <button className="button button-primary flow-render-link" onClick={() => flow.go('render')}>下一步 · 生成人声 <ChevronRight size={16} /></button>
                  </aside>
                </section>
                  </div>
                  {flow.stage === 'render' && <div className="studio-stage">
                    <section className="panel studio-render">
                      <div className="studio-heading"><div className="step-chip">02 <span>VOCAL STEM</span></div>
                        <h2>用原唱音色重唱</h2>
                        <p>{reusable?.size ? `复用 ${reusable.size} 句，待重唱 ${pendingCount} 句。已试听的干声也会用于拼接。` : '首次逐句重唱全部歌词。修改后只补唱受影响的句子，句间保持静音。'}</p>
                      </div>
                      <div className="studio-controls">
                        <div className="render-controls">
                          <h3>重唱参数</h3>
                        <div className="render-control-group"><label htmlFor="step-range"><span>扩散步数</span><b>{steps}<small> / 64</small></b></label><input id="step-range" type="range" min="8" max="64" step="4" value={steps} onChange={(event) => setSteps(Number(event.target.value))} disabled={timingLocked} /><div className="range-captions"><span>更快</span><span>越高越慢，细节计算越多</span><span>更细</span></div></div>
                        <div className="pitch-control">
                          <label htmlFor="render-pitch"><span>重唱旋律移调</span><b>{pitchShift > 0 ? `+${pitchShift}` : pitchShift}<small> 半音</small></b></label>
                          <input id="render-pitch" type="range" min="-12" max="12" step="1" value={pitchShift} onChange={(event) => setPitchShift(Number(event.target.value))} disabled={timingLocked} />
                          <div className="range-captions"><span>−12</span><span>低一个八度可试 +12</span><span>+12</span></div>
                          <small>只调整生成旋律，原曲伴奏不变，试听与整曲共用此设置。</small>
                        </div>
                        </div>
                        <div className="render-controls">
                          <h3>人声后处理</h3>
                        <div className="render-control-group vocal-postprocess-controls">
                          <label className="postprocess-check-label" htmlFor="normalize-vocals"><span><input id="normalize-vocals" type="checkbox" checked={normalizeVocals} onChange={(event) => setNormalizeVocals(event.target.checked)} disabled={timingLocked} />统一人声音量</span>{normalizeVocals && <b>{targetVocalLufs} <small>LUFS</small></b>}</label>
                          {normalizeVocals && <><input id="target-vocal-lufs" type="range" min="-24" max="-12" step="1" value={targetVocalLufs} onChange={(event) => setTargetVocalLufs(Number(event.target.value))} disabled={timingLocked} /><div className="range-captions"><span>更轻 −24</span><span>更响 −12</span></div></>}
                          <label htmlFor="denoise-strength"><span>降噪强度</span><b>{denoiseStrength === 0 ? '关闭' : `${denoiseStrength}%`}</b></label>
                          <input id="denoise-strength" type="range" min="0" max="80" step="5" value={denoiseStrength} onChange={(event) => setDenoiseStrength(Number(event.target.value))} disabled={timingLocked} />
                          <div className="range-captions"><span>关闭</span><span>仅处理新生成句</span><span>增强</span></div>
                          {hasVocalDraft && <button className="button button-quiet mix-apply-button" onClick={() => void reprocessVocalDraft()} disabled={!vocalPostprocessSettingsChanged || vocalPostprocessBusy || generationBusy || voiceConversionBusy || vocalMixBusy || timingSaving || draftSaveStatus !== 'saved'}>{vocalPostprocessBusy ? <LoaderCircle size={12} className="spin" /> : <RefreshCw size={12} />}{needsVocalRebuild ? '仅用生成片段重拼' : '重新处理人声版'}</button>}
                        </div>
                      </div>
                      </div>
                      <div className="render-action">{generationBusy || vocalPostprocessBusy ? <button className="button button-danger" onClick={cancelGeneration}><Square size={15} fill="currentColor" />停止当前任务</button> : <>
                        <button className="button button-primary button-render" onClick={() => void startGeneration()} disabled={!renderCount || renderLocked}>
                          <WandSparkles size={17} />{pendingCount === 0 ? '直接重新拼接' : reusable?.size ? '补唱并拼接' : '生成整轨人声'}
                          {pendingCount !== null && <span>{pendingCount || renderCount} 句</span>}
                        </button>
                        {Boolean(reusable?.size) && <button className="text-button" onClick={() => void startGeneration(true)} disabled={renderLocked}>全部重新生成</button>}
                      </>}</div>
                    </section>
                    {project.vocal_draft && <section className="panel vocal-draft-panel">
                      <div className="vocal-draft-icon"><Mic2 size={17} /></div>
                      <div className="final-title vocal-draft-title"><span className="micro-label">VOCAL STEM · {project.vocal_draft.changed_lines} 句重唱</span><b>{project.legacy_voice ? '旧版人声' : '原唱音色 · 改词人声'}</b><small>{project.vocal_draft.normalize_vocals ? `统一音量 ${project.vocal_draft.target_lufs} LUFS` : '未统一人声音量'} · {project.vocal_draft.denoise_strength ? `降噪 ${project.vocal_draft.denoise_strength}%` : '未降噪'}</small></div>
                      <AudioPlayer src={`${projectAsset(project.id, 'edited-vocals')}?v=${project.vocal_draft.created_at}`} durationHint={project.duration} label="改词人声版" variant="master" />
                      <a className="button button-quiet vocal-download" href={projectAsset(project.id, 'edited-vocals')} download><Download size={14} />下载人声 WAV</a>
                      {project.vocal_draft.changed_lines < renderCount && <small className="vocal-draft-settings-note">当前版本已重唱 {project.vocal_draft.changed_lines} / {renderCount} 句。重新拼接可补齐剩余歌词。</small>}
                      {vocalPostprocessSettingsChanged && <small className="vocal-draft-settings-note">{needsVocalRebuild ? '旧版人声可能含原唱。「仅用生成片段重拼」只使用已生成的唱句。' : '后处理选项已改动，请先重新处理并试听。'}</small>}
                    </section>}
                  </div>}
                  <div className="studio-stage" hidden={flow.stage !== 'convert'}>
                    {(!canContinue) &&
                      <RenderRequired flow={flow} legacy={project.legacy_voice} pending={vocalPostprocessSettingsChanged} />}
                    {!project.legacy_voice && <VoiceConversionPanel phraseCount={project.phrase_count} key={project.id} projectId={project.id} conversion={project.voice_conversion} sourceReady={canContinue} busy={timingLocked || draftSaveStatus !== 'saved'} refreshToken={voiceRefresh} onManage={() => setShowVoiceManager(true)} onJob={connectVoiceJob} />}
                  </div>
                  {flow.stage === 'mix' && <div className="studio-stage">
                    {!canContinue || (!hasVocalDraft && !project.voice_conversion) ?
                      <RenderRequired flow={flow} legacy={project.legacy_voice} pending={vocalPostprocessSettingsChanged} /> :
                      <section className="panel studio-render">
                        <div className="studio-heading"><div className="step-chip">04 <span>MASTER</span></div><h2>合成整曲</h2></div>
                        <MixSource flow={flow} voice={project.voice_conversion?.voice_name} base="原唱音色 · 改词人声" disabled={timingLocked} convertedOnly={!hasVocalDraft} />
                        <div className="studio-controls">
                          <div className="render-controls">
                        <div className="render-control-group mix-volume-control"><label htmlFor="accompaniment-volume-range"><span>成片伴奏音量</span><span className="mix-volume-value"><input aria-label="成片伴奏音量百分比" type="number" min="0" max="200" step="1" value={accompanimentVolumePercent} onChange={(event) => setAccompanimentVolumePercent(Math.max(0, Math.min(200, Number(event.target.value) || 0)))} disabled={generationBusy || vocalPostprocessBusy || vocalMixBusy} />%</span></label><input id="accompaniment-volume-range" type="range" min="0" max="200" step="1" value={accompanimentVolumePercent} onChange={(event) => setAccompanimentVolumePercent(Number(event.target.value))} disabled={generationBusy || vocalPostprocessBusy || vocalMixBusy} /><div className="range-captions"><span>0%</span><span>100% 原始音量</span><span>200%</span></div>{accompanimentVolumePercent > 100 && <small className="mix-volume-warning">高于 100% 可能导致峰值削波</small>}</div>
                          </div>
                          <div className="render-controls">
                        <div className="render-control-group vocal-postprocess-controls">
                          <label className="postprocess-check-label" htmlFor="full-song-accompaniment"><span><input id="full-song-accompaniment" type="checkbox" checked={useFullSongAccompaniment} onChange={(event) => setUseFullSongAccompaniment(event.target.checked)} disabled={generationBusy || vocalPostprocessBusy || vocalMixBusy} />使用整曲去人声伴奏</span></label>
                          <small className="postprocess-note">从原曲全长减去分离人声，保留句间伴奏。可能残留少量原唱。</small>
                            </div>
                          </div>
                        </div>
                        <div className="flow-actions">
                      <button className="button button-primary vocal-mix-button" onClick={() => void mixVocalDraft(flow.converted)} disabled={timingLocked || draftSaveStatus !== 'saved' || (!hasVocalDraft && !flow.converted)} title={vocalPostprocessSettingsChanged ? '先重新处理人声版，再合成到伴奏' : '将当前试听的人声版与伴奏合成'}>{vocalMixBusy ? <LoaderCircle size={13} className="spin" /> : <Volume2 size={14} />}{vocalMixBusy ? '正在合成…' : hasGeneratedSong ? '重新合成到伴奏' : '合成到伴奏'}</button>
                        </div>
                      </section>}
                    {hasGeneratedSong && <section className="panel final-panel"><div className="final-icon"><Check size={19} /></div><div className="final-title"><span className="micro-label">FINAL MASTER · {project.last_generation?.steps} STEPS</span><b>{project.legacy_voice ? '历史成品' : project.last_generation?.voice_converted ? '换声版成品' : '原唱音色成品'}</b><small>{project.last_generation?.changed_lines} 句重唱{project.last_generation?.pitch_shift ? ` · 旋律 ${project.last_generation.pitch_shift > 0 ? '+' : ''}${project.last_generation.pitch_shift} 半音` : ''} · 伴奏 {project.last_generation?.accompaniment_volume_percent ?? 100}% · WAV / 44.1 kHz</small></div><AudioPlayer src={`${projectAsset(project.id, 'final')}?v=${project.last_generation?.created_at}`} durationHint={project.duration} label="整曲成品" variant="master" /><a className="button button-download" href={projectAsset(project.id, 'final')} download><Download size={16} />下载 WAV</a></section>}
                  </div>}
                  {flow.stage !== 'edit' && <FlowNext flow={flow} ready={canContinue && Boolean(hasVocalDraft || project.voice_conversion)}
                    voice={project.voice_conversion?.voice_name} convertedOnly={!hasVocalDraft} />}
                </>
              )}
            </>
          )}
      <footer className="page-footer"><span>SONG OF THESEUS <i>·</i> YOUR VOICE, YOUR CUT</span><span>PROCESSING RUNS LOCALLY <span className="footer-pulse" /></span></footer>
          </>}
        </div>
      </main>
      {showVoiceManager && <VoiceModelManager onClose={() => { setShowVoiceManager(false); setVoiceRefresh((value) => value + 1); }} onChanged={() => setVoiceRefresh((value) => value + 1)} />}
      {showSettings && <div className="modal-backdrop setup-backdrop" onMouseDown={(event) => { if (event.target === event.currentTarget) closeSettings(); }}>
        <section className="panel setup-modal" role="dialog" aria-modal="true" aria-label="设置与模型">
          <div className="singer-modal-heading">
            <div><div className="step-chip"><Settings2 size={13} /> MODEL SETUP</div><h2>{setupModels?.ready ? '设置与模型' : '准备本地模型'}</h2><p>首次运行先准备推理权重；下载完成后会自动安装到应用的数据目录。</p></div>
            <button className="icon-button" aria-label="关闭设置" onClick={closeSettings}><X size={16} /></button>
          </div>
          {setupError && <div className="alert alert-error setup-error"><X size={15} /><span>{setupError}</span><button onClick={() => setSetupError('')} aria-label="关闭错误"><X size={13} /></button></div>}
          {!setupModels ? <div className="setup-loading"><LoaderCircle size={18} className="spin" />正在读取模型状态…</div> : <>
            <div className="setup-summary"><span className={setupModels.core_ready ? 'setup-summary-ready' : ''}><i />{setupModels.core_ready ? '推理模型已就绪' : '需要下载核心推理模型'}</span><small>数据目录 <code>{setupModels.data_root}</code></small></div>
            <div className="setup-model-list">
              {setupModels.models.map((model) => {
                const busy = model.status === 'downloading' || model.status === 'uploading' || setupActionId === model.id;
                const uploading = model.status === 'uploading' || setupUploadProgress[model.id] !== undefined;
                const progress = uploading ? setupUploadProgress[model.id] ?? model.progress * 100 : model.progress * 100;
                const accepted = model.id === 'singing' ? '.zip,.safetensors' : model.id === 'soulx' ? '.pt,.zip' : model.id === 'demucs' ? '.zip,.th' : '.zip';
                const uploadHint = model.id === 'singing'
                  ? '可上传完整 model.safetensors，或包含它的 ZIP。'
                  : model.id === 'soulx'
                    ? '可上传官方 model.pt、rmvpe.pt 或两者的 ZIP。点击下载可补齐余下文件与独立依赖。'
                  : model.id === 'demucs'
                    ? '上传 htdemucs 检查点文件，或包含该文件的 ZIP。'
                    : 'ZIP 需包含 model.bin、config.json、tokenizer.json、vocabulary.json 和 preprocessor_config.json。';
                return <article className={`setup-model-card ${model.ready ? 'setup-model-ready' : ''}`} key={model.id}>
                  <div className="setup-model-icon">{model.id === 'singing' || model.id === 'soulx' ? <AudioLines size={18} /> : model.id === 'demucs' ? <Headphones size={18} /> : <FileText size={18} />}</div>
                  <div className="setup-model-main">
                    <div className="setup-model-heading"><div><b>{model.name}</b><span>{model.description}</span></div><i className={model.ready ? 'ready' : busy ? 'busy' : ''}>{model.ready ? '已就绪' : busy ? (uploading ? '正在接收' : '正在下载') : model.status === 'failed' ? '需重试' : '待安装'}</i></div>
                    {!model.ready && <div className="setup-model-progress"><span style={{ width: `${busy ? Math.max(3, progress) : 0}%` }} /></div>}
                    {busy && <small className="setup-model-message">{uploading ? `上传进度 ${Math.round(progress)}%` : model.message || `下载进度 ${Math.round(progress)}%`}</small>}
                    {!busy && !model.ready && model.message && <small className="setup-model-message">{model.message}</small>}
                    {model.error && !busy && <small className="setup-model-error">{model.error}</small>}
                    <div className="setup-model-meta"><span>{model.size}</span><span>安装到 <code>{model.path}</code></span><a href={model.source_url} target="_blank" rel="noreferrer">官方来源 <ChevronRight size={11} /></a></div>
                    <div className="setup-model-actions">
                      {!model.ready && <button className="button button-primary" onClick={() => void downloadSetupModel(model)} disabled={busy || setupActionId !== ''}>{busy && !uploading ? <LoaderCircle size={13} className="spin" /> : <Download size={13} />}下载官方权重</button>}
                      <label className={`button button-quiet setup-upload-button ${busy || setupActionId !== '' ? 'disabled' : ''}`}>
                        {uploading ? <LoaderCircle size={13} className="spin" /> : <Upload size={13} />}{model.ready ? '替换本地文件' : '手动上传'}
                        <input type="file" accept={accepted} disabled={busy || setupActionId !== ''} onChange={(event) => { const file = event.currentTarget.files?.[0]; event.currentTarget.value = ''; if (file) void uploadSetupModel(model, file); }} />
                      </label>
                      {!model.ready && <small className="setup-upload-hint">{uploadHint}</small>}
                    </div>
                  </div>
                </article>;
              })}
            </div>
            <div className="setup-footer"><span>模型权重保存在 <code>{setupModels.model_root}</code>，可通过挂载目录备份。</span><button className="text-button" onClick={closeSettings}>{setupModels.ready ? '完成' : '稍后设置'}</button></div>
          </>}
        </section>
      </div>}
    </div>
  );
}

function JobMeter({ job }: { job: Job | null }) {
  if (!job) return <div className="meter-placeholder"><span />后台工作线程</div>;
  return <div className="job-meter"><div><span>{job.label}</span><b>{Math.round(job.progress * 100)}%</b></div><div className="progress-track"><span style={{ width: `${Math.max(3, job.progress * 100)}%` }} /></div></div>;
}

function JobBanner({ job, onCancel }: { job: Job | null; onCancel: () => void }) {
  if (!job) return null;
  const isBusy = job.status === 'queued' || job.status === 'running';
  return <section className={`panel job-banner ${isBusy ? 'job-working' : job.status}`}><div className="job-banner-icon">{job.status === 'succeeded' ? <Check size={19} /> : job.status === 'failed' ? <X size={19} /> : <LoaderCircle size={19} className={isBusy ? 'spin' : ''} />}</div><div className="job-banner-copy"><span className="micro-label">{job.kind === 'prepare' ? 'AUDIO PREPARATION' : 'SONG RENDER QUEUE'} · {statusLabel(job.status)}</span><b>{job.label}</b>{job.error && <small>{job.error}</small>}</div>{Boolean(job.line_count) && <div className="job-line-count"><b>{job.lines_done ?? 0}<small>/{job.line_count}</small></b><span>句</span></div>}<JobMeter job={job} />{isBusy && ['generate_song', 'postprocess_vocals', 'voice_conversion'].includes(job.kind) && <button className="icon-button cancel-job" onClick={onCancel} title="停止任务"><Square size={14} /></button>}</section>;
}


export default App;
