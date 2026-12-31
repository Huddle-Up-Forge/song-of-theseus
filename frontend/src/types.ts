export type Segment = {
  start: number;
  end: number;
  original: string;
  edited: string;
  voice_reference_index?: number | null;
};

export type Job = {
  id: string;
  project_id: string;
  parent_id: string | null;
  kind: string;
  line_index?: number;
  status: 'queued' | 'running' | 'succeeded' | 'failed' | 'canceled' | string;
  progress: number;
  label: string;
  error: string | null;
  result: { asset_url?: string; line_index?: number } | null;
  line_count?: number;
  lines_done?: number;
  cancel_requested?: boolean;
  created_at: string;
  updated_at: string;
};

export type SingingEngine = 'plus' | 'soulx';

export type Project = {
  singing_engine: SingingEngine;
  render_settings?: {
    steps?: number; pitch_shift?: number; normalize_vocals?: boolean; target_lufs?: number;
    denoise_strength?: number; accompaniment_volume_percent?: number; suggested_accompaniment_volume_percent?: number;
    use_full_song_accompaniment?: boolean;
  };
  phrase_count?: number;
  id: string;
  title?: string;
  status: 'preparing' | 'ready' | 'failed' | string;
  lyrics_source?: string;
  legacy_voice?: boolean;
  voice_conversion: VoiceConversion | null;
  duration: number;
  segments: Segment[];
  created_at: string;
  last_generation: { steps: number; pitch_shift?: number; accompaniment_volume_percent?: number; use_full_song_accompaniment?: boolean; normalize_vocals?: boolean; target_lufs?: number; denoise_strength?: number; voice_converted?: boolean; voice_conversion_id?: string | null; changed_lines: number; created_at: string } | null;
  vocal_draft: {
    generated_only?: boolean | null;
    run_id: string;
    steps: number;
    pitch_shift?: number;
    normalize_vocals: boolean;
    target_lufs: number;
    denoise_strength: number;
    suggested_accompaniment_volume_percent?: number;
    changed_lines: number;
    created_at: string;
  } | null;
  latest_previews: Record<string, { lyrics: string; created_at: string }>;
  jobs: Job[];
};

export type VoiceConversion = {
  id: string;
  voice_model_id: string;
  voice_name: string;
  speaker: string;
  semitones: number;
  device?: 'auto' | 'cuda' | 'cpu';
  chunk_seconds?: 4 | 8 | 12;
  chunk_mode?: 'phrases' | 'fixed' | null;
  created_at: string;
};

export type VoiceModel = {
  id: string;
  name: string;
  encoder: string;
  sample_rate: number;
  speakers: Record<string, number>;
  created_at: string;
};

export type VoiceSetup = {
  status: string;
  progress: number;
  message: string;
  error: string;
  runtime_ready: boolean;
  assets_ready: boolean;
  model_dir: string;
  assets: { name: string; ready: boolean; url: string }[];
};

export type MidiTrack = {
  index: number;
  name: string;
  program: number;
  is_drum: boolean;
  note_count: number;
  duration: number;
};

export type MidiNote = {
  start: number;
  end: number;
  pitch: number;
  velocity: number;
};

export type MidiLyricLine = {
  id: string;
  original: string;
  edited: string;
  allocationUnits?: number;
  /** User-corrected phrase start in seconds; absent means use the lyric-to-MIDI allocation. */
  startOverride?: number;
};

export type MidiLyricLinePayload = {
  index: number;
  start: number;
  end: number;
  lyrics: string;
};

export type MidiSection = {
  index: number;
  start: number;
  end: number;
  original: string;
  edited: string;
  has_notes: boolean;
  note_count: number;
  notes: MidiNote[];
};

export type MidiProject = {
  singing_engine: SingingEngine;
  render_settings?: Project['render_settings'];
  phrase_count?: number;
  id: string;
  title?: string;
  status: string;
  workflow_type: 'midi';
  duration: number;
  midi_filename: string;
  tracks: MidiTrack[];
  selected_track_index: number;
  segments: MidiSection[];
  legacy_voice?: boolean;
  voice_conversion: VoiceConversion | null;
  midi_accompaniment: { name: string } | null;
  mixed: boolean;
  midi_mix: { volume: number; use_converted: boolean };
  lrc_draft?: { source: string; lines: MidiLyricLine[]; enabled: boolean } | null;
  created_at: string;
  last_generation: Project['last_generation'];
  jobs: Job[];
};

export type VoiceProject = {
  id: string;
  title?: string;
  workflow_type: 'voice';
  duration: number;
  voice_filename: string;
  voice_conversion: VoiceConversion | null;
  accompaniment_name: string | null;
  last_generation: Project['last_generation'];
  jobs: Job[];
};

export type Health = {
  online: boolean;
  device: string;
  gpu_name: string;
  gpu_free_gib: number | null;
  gpu_total_gib: number | null;
  queued_tasks: number;
  running_tasks: number;
  scheduler_workers: number;
  transcription: boolean;
};

export type SetupModel = {
  id: 'singing' | 'soulx' | 'demucs' | 'whisper';
  name: string;
  description: string;
  size: string;
  source_url: string;
  path: string;
  ready: boolean;
  status: 'ready' | 'missing' | 'downloading' | 'uploading' | 'failed' | string;
  progress: number;
  message: string;
  error: string;
  downloaded_bytes: number;
  total_bytes: number;
};

export type SetupModels = {
  ready: boolean;
  core_ready: boolean;
  data_root: string;
  model_root: string;
  models: SetupModel[];
};

export type WorkspaceSummary = {
  id: string;
  workflow_type: 'rewrite' | 'midi' | 'voice';
  title: string;
  status: string;
  duration: number;
  line_count: number;
  created_at: string;
  updated_at: string;
  singer_name: string | null;
  last_generation: { steps: number; changed_lines: number } | null;
};
