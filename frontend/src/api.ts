import type { Health, SingingEngine, Job, MidiLyricLine, MidiLyricLinePayload, MidiProject, Project, SetupModels, VoiceModel, VoiceProject, VoiceSetup, WorkspaceSummary } from './types';

async function request<T>(url: string, init?: RequestInit): Promise<T> {
  const response = await fetch(url, init);
  if (!response.ok) {
    let message = `请求失败（${response.status}）`;
    try {
      const body = await response.json();
      message = typeof body.detail === 'string' ? body.detail : message;
    } catch {
      // Use the HTTP status when the response is not JSON.
    }
    throw new Error(message);
  }
  return response.json() as Promise<T>;
}

export const api = {
  voiceProject: (id: string) => request<VoiceProject>(`/api/voice-projects/${id}`),
  createVoiceProject: (file: File) => {
    const form = new FormData();
    form.append('file', file);
    return request<VoiceProject>('/api/voice-projects', { method: 'POST', body: form });
  },
  uploadVoiceAccompaniment: (id: string, file: File) => {
    const form = new FormData();
    form.append('file', file);
    return request<VoiceProject>(`/api/voice-projects/${id}/accompaniment`, { method: 'POST', body: form });
  },
  removeVoiceAccompaniment: (id: string) => request<VoiceProject>(`/api/voice-projects/${id}/accompaniment`, { method: 'DELETE' }),
  mixVoice: (id: string, volume: number, useConverted: boolean) => request<VoiceProject>(`/api/voice-projects/${id}/mix`, {
    method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ accompaniment_volume_percent: volume, use_converted: useConverted }),
  }),
  voiceSetup: () => request<VoiceSetup>('/api/voice-conversion/setup'),
  installVoiceSetup: () => request<VoiceSetup>('/api/voice-conversion/setup', { method: 'POST' }),
  uploadVoiceAsset: (name: string, file: File) => {
    const form = new FormData();
    form.append('file', file);
    return request<VoiceSetup>(`/api/voice-conversion/assets/${encodeURIComponent(name)}`, { method: 'POST', body: form });
  },
  voiceModels: () => request<VoiceModel[]>('/api/voice-models'),
  importVoiceModel: (name: string, file: File, config?: File) => {
    const form = new FormData();
    form.append('name', name);
    form.append('file', file);
    if (config) form.append('config', config);
    return request<VoiceModel>('/api/voice-models', { method: 'POST', body: form });
  },
  deleteVoiceModel: (id: string) => request<{ status: string }>(`/api/voice-models/${id}`, { method: 'DELETE' }),
  convertVoice: (id: string, voiceModelId: string, speaker: string, semitones: number, device: 'auto' | 'cuda' | 'cpu', chunkSeconds: 'phrases' | 4 | 8 | 12) =>
    request<{ job_id: string }>(`/api/projects/${id}/voice-conversion`, {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ voice_model_id: voiceModelId, speaker, semitones, device, ...(chunkSeconds === 'phrases' ? { chunk_mode: 'phrases' } : { chunk_mode: 'fixed', chunk_seconds: chunkSeconds }) }),
    }),
  applyMidiConversion: (id: string) => request<MidiProject>(`/api/projects/${id}/voice-conversion/apply-midi`, { method: 'POST' }),
  uploadMidiAccompaniment: (id: string, file: File) => {
    const form = new FormData();
    form.append('file', file);
    return request<MidiProject>(`/api/midi-projects/${id}/accompaniment`, { method: 'POST', body: form });
  },
  removeMidiAccompaniment: (id: string) => request<MidiProject>(`/api/midi-projects/${id}/accompaniment`, { method: 'DELETE' }),
  mixMidi: (id: string, volume: number, useConverted: boolean) => request<MidiProject>(`/api/midi-projects/${id}/mix`, {
    method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ accompaniment_volume_percent: volume, use_converted: useConverted }),
  }),
  health: () => request<Health>('/api/health'),
  setupModels: () => request<SetupModels>('/api/setup/models'),
  selectEngine: <T extends Project | MidiProject>(project: T, engine: SingingEngine) =>
    request<T>(`/api/projects/${project.id}/singing-engine`, {
      method: 'PUT', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ engine }),
    }),
  downloadModel: (id: string) => request<SetupModels>(`/api/setup/models/${id}/download`, { method: 'POST' }),
  uploadModel: (id: string, file: File, onProgress: (percent: number) => void) =>
    new Promise<SetupModels>((resolve, reject) => {
      const form = new FormData();
      form.append('file', file);
      const xhr = new XMLHttpRequest();
      xhr.open('POST', `/api/setup/models/${id}/upload`);
      xhr.upload.onprogress = (event) => {
        if (event.lengthComputable) onProgress(Math.round((event.loaded / event.total) * 100));
      };
      xhr.onerror = () => reject(new Error('模型上传连接中断。'));
      xhr.onload = () => {
        let body: { detail?: string } | SetupModels;
        try {
          body = JSON.parse(xhr.responseText) as { detail?: string } | SetupModels;
        } catch {
          reject(new Error(`上传失败（${xhr.status}）`));
          return;
        }
        if (xhr.status < 200 || xhr.status >= 300) {
          reject(new Error('detail' in body ? body.detail || `上传失败（${xhr.status}）` : `上传失败（${xhr.status}）`));
          return;
        }
        resolve(body as SetupModels);
      };
      xhr.send(form);
    }),
  workspaces: () => request<WorkspaceSummary[]>('/api/workspaces'),
  renameWorkspace: (id: string, title: string) => request<{ id: string; title: string }>(`/api/workspaces/${id}`, {
    method: 'PUT',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ title }),
  }),
  duplicateWorkspace: (id: string) => request<WorkspaceSummary>(`/api/workspaces/${id}/duplicate`, { method: 'POST' }),
  deleteWorkspace: (id: string) => request<{ id: string; status: string }>(`/api/workspaces/${id}`, { method: 'DELETE' }),
  project: (id: string) => request<Project>(`/api/projects/${id}`),
  midiProject: (id: string) => request<MidiProject>(`/api/midi-projects/${id}`),
  saveLyricsDraft: (id: string, lyrics: string[], originals: string[], voiceReferenceIndices: (number | null)[], revision: number, keepalive = false) =>
    request<{ status: string; revision: number; final_invalidated: boolean }>(`/api/projects/${id}/draft`, {
      method: 'PUT',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ lyrics, originals, voice_reference_indices: voiceReferenceIndices, revision }),
      keepalive,
    }),
  saveMidiDraft: (id: string, edited: string[], lrcSource: string, lrcLines: MidiLyricLine[], useLrcLyrics: boolean) =>
    request<{ status: string }>(`/api/midi-projects/${id}/draft`, {
      method: 'PUT',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        edited,
        lrc_source: lrcSource,
        lrc_lines: lrcLines,
        use_lrc_lyrics: useLrcLyrics,
      }),
    }),
  selectMidiTrack: (id: string, trackIndex: number) =>
    request<MidiProject>(`/api/midi-projects/${id}/track`, {
      method: 'PUT',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ track_index: trackIndex }),
    }),
  generateMidi: (id: string, lyrics: string[], steps: number, pitchShift: number, forceRegenerate = false, engine?: SingingEngine) =>
    request<{ job_id: string; status: string }>(`/api/midi-projects/${id}/generate`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ lyrics, steps, pitch_shift: pitchShift, singing_engine: engine, force_regenerate: forceRegenerate }),
    }),
  generateMidiLines: (id: string, lines: MidiLyricLinePayload[], steps: number, pitchShift: number, forceRegenerate = false, engine?: SingingEngine) =>
    request<{ job_id: string; status: string }>(`/api/midi-projects/${id}/generate`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ lines, steps, pitch_shift: pitchShift, singing_engine: engine, force_regenerate: forceRegenerate }),
    }),
  previewMidiLine: (id: string, line: MidiLyricLinePayload, steps: number, pitchShift: number, engine?: SingingEngine) =>
    request<{ job_id: string; status: string }>(`/api/midi-projects/${id}/preview`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ ...line, steps, pitch_shift: pitchShift, singing_engine: engine }),
    }),
  updateTimings: (id: string, starts: number[], ends: number[]) =>
    request<{ starts: number[]; ends: number[]; changed_indices?: number[]; invalidated_preview_indices: number[]; final_invalidated: boolean }>(`/api/projects/${id}/timings`, {
      method: 'PUT',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ starts, ends }),
    }),
  updateLyricsLines: (id: string, lines: Project['segments']) =>
    request<{ segments: Project['segments']; final_invalidated: boolean }>(`/api/projects/${id}/lines`, {
      method: 'PUT',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ lines }),
    }),
  preview: (id: string, index: number, lyrics: string, steps: number, pitchShift: number, engine?: SingingEngine) =>
    request<{ job_id: string; status: string }>(`/api/projects/${id}/preview`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ index, lyrics, steps, pitch_shift: pitchShift, singing_engine: engine }),
    }),
  renderPlan: (id: string, steps: number, pitchShift: number) =>
    request<{ reusable: number[] }>(`/api/projects/${id}/render-plan?steps=${steps}&pitch_shift=${pitchShift}`),
  generate: (id: string, lines: { index: number; text: string }[], steps: number, pitchShift: number, accompanimentVolumePercent: number, normalizeVocals: boolean, targetLufs: number, denoiseStrength: number, forceRegenerate = false, engine?: SingingEngine) =>
    request<{ job_id: string; status: string; changed_lines: number; reused_lines: number; total_lines: number }>(`/api/projects/${id}/generate`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ lines, steps, pitch_shift: pitchShift, singing_engine: engine, accompaniment_volume_percent: accompanimentVolumePercent, normalize_vocals: normalizeVocals, target_lufs: targetLufs, denoise_strength: denoiseStrength, force_regenerate: forceRegenerate }),
    }),
  postprocessVocalDraft: (id: string, normalizeVocals: boolean, targetLufs: number, denoiseStrength: number) =>
    request<{ job_id: string; status: string }>(`/api/projects/${id}/vocal-draft/postprocess`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ normalize_vocals: normalizeVocals, target_lufs: targetLufs, denoise_strength: denoiseStrength }),
    }),
  mixVocalDraft: (id: string, accompanimentVolumePercent: number, useConverted = false, useFullSongAccompaniment = false) =>
    request<{ last_generation: NonNullable<Project['last_generation']> }>(`/api/projects/${id}/vocal-draft/mix`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ accompaniment_volume_percent: accompanimentVolumePercent, use_converted: useConverted, use_full_song_accompaniment: useFullSongAccompaniment }),
    }),
  remix: (id: string, accompanimentVolumePercent: number, useFullSongAccompaniment?: boolean) =>
    request<{ last_generation: NonNullable<Project['last_generation']> }>(`/api/projects/${id}/remix`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ accompaniment_volume_percent: accompanimentVolumePercent, use_full_song_accompaniment: useFullSongAccompaniment }),
    }),
  cancel: (id: string) => request<Job>(`/api/jobs/${id}/cancel`, { method: 'POST' }),
};

export function uploadMidiProject(
  midi: File,
  onProgress: (percent: number) => void,
): Promise<MidiProject> {
  return new Promise((resolve, reject) => {
    const form = new FormData();
    form.append('midi_file', midi);
    const xhr = new XMLHttpRequest();
    xhr.open('POST', '/api/midi-projects');
    xhr.upload.onprogress = (event) => {
      if (event.lengthComputable) onProgress(Math.round((event.loaded / event.total) * 100));
    };
    xhr.onerror = () => reject(new Error('无法连接本地服务。'));
    xhr.onload = () => {
      let body: Record<string, unknown> = {};
      try {
        body = JSON.parse(xhr.responseText) as Record<string, unknown>;
      } catch {
        reject(new Error(`服务器返回异常（${xhr.status}）`));
        return;
      }
      if (xhr.status >= 200 && xhr.status < 300) {
        resolve(body as MidiProject);
      } else {
        reject(new Error(typeof body.detail === 'string' ? body.detail : `MIDI 上传失败（${xhr.status}）`));
      }
    };
    xhr.send(form);
  });
}

export function uploadProject(
  audio: File,
  lrc: File | null,
  pastedLrc: string,
  autoTranscribe: boolean,
  onProgress: (percent: number) => void,
): Promise<{ project_id: string; job_id: string; status: string }> {
  return new Promise((resolve, reject) => {
    const form = new FormData();
    form.append('audio', audio);
    if (lrc) form.append('lrc_file', lrc);
    if (pastedLrc.trim()) form.append('pasted_lrc', pastedLrc);
    form.append('auto_transcribe', String(autoTranscribe));
    const xhr = new XMLHttpRequest();
    xhr.open('POST', '/api/projects');
    xhr.upload.onprogress = (event) => {
      if (event.lengthComputable) onProgress(Math.round((event.loaded / event.total) * 100));
    };
    xhr.onerror = () => reject(new Error('无法连接本地服务。'));
    xhr.onload = () => {
      let body: Record<string, unknown> = {};
      try {
        body = JSON.parse(xhr.responseText) as Record<string, unknown>;
      } catch {
        reject(new Error(`服务器返回异常（${xhr.status}）`));
        return;
      }
      if (xhr.status >= 200 && xhr.status < 300) {
        resolve(body as { project_id: string; job_id: string; status: string });
      } else {
        reject(new Error(typeof body.detail === 'string' ? body.detail : `上传失败（${xhr.status}）`));
      }
    };
    xhr.send(form);
  });
}

export function watchJob(id: string, onUpdate: (job: Job) => void): EventSource {
  const events = new EventSource(`/api/jobs/${id}/events`);
  events.onmessage = (event) => {
    try {
      const job = JSON.parse(event.data) as Job;
      onUpdate(job);
      if (['succeeded', 'failed', 'canceled'].includes(job.status)) events.close();
    } catch {
      // Ignore malformed event payloads; EventSource reconnects automatically.
    }
  };
  return events;
}
