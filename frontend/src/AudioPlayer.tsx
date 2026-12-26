import { useEffect, useRef, useState } from 'react';
import { Pause, Play, Volume2, VolumeX } from 'lucide-react';

function formatAudioTime(seconds: number) {
  if (!Number.isFinite(seconds) || seconds < 0) return '00:00';
  const minutes = Math.floor(seconds / 60).toString().padStart(2, '0');
  const remainder = Math.floor(seconds % 60).toString().padStart(2, '0');
  return `${minutes}:${remainder}`;
}

export default function AudioPlayer({
  src,
  durationHint = 0,
  label,
  variant,
  autoPlay = false,
}: {
  src: string;
  durationHint?: number;
  label: string;
  variant: 'source' | 'master' | 'inspector';
  autoPlay?: boolean;
}) {
  const audioRef = useRef<HTMLAudioElement>(null);
  const [playing, setPlaying] = useState(false);
  const [currentTime, setCurrentTime] = useState(0);
  const [actualDuration, setActualDuration] = useState(0);
  const [muted, setMuted] = useState(false);
  const [loadError, setLoadError] = useState(false);
  const duration = actualDuration || durationHint;

  useEffect(() => {
    setPlaying(false);
    setCurrentTime(0);
    setActualDuration(0);
    setLoadError(false);
  }, [src]);

  useEffect(() => {
    if (!autoPlay) return;
    const audio = audioRef.current;
    if (!audio) return;
    let cancelled = false;
    void audio.play().then(() => {
      if (!cancelled) setLoadError(false);
    }).catch(() => {
      if (!cancelled) setLoadError(true);
    });
    return () => { cancelled = true; };
  }, [autoPlay, src]);

  const togglePlayback = async () => {
    const audio = audioRef.current;
    if (!audio) return;
    if (audio.paused) {
      try {
        await audio.play();
        setLoadError(false);
      } catch {
        setLoadError(true);
      }
    } else {
      audio.pause();
    }
  };

  const seek = (event: React.ChangeEvent<HTMLInputElement>) => {
    const audio = audioRef.current;
    const nextTime = Number(event.currentTarget.value);
    if (audio && Number.isFinite(nextTime)) {
      audio.currentTime = nextTime;
      setCurrentTime(nextTime);
    }
  };

  const toggleMute = () => {
    const audio = audioRef.current;
    if (!audio) return;
    audio.muted = !audio.muted;
    setMuted(audio.muted);
  };

  return (
    <div className={`audio-player audio-player-${variant}`} role="group" aria-label={label}>
      <audio
        ref={audioRef}
        className="audio-element"
        src={src}
        preload="metadata"
        onTimeUpdate={(event) => setCurrentTime(event.currentTarget.currentTime)}
        onLoadedMetadata={(event) => {
          setActualDuration(Number.isFinite(event.currentTarget.duration) ? event.currentTarget.duration : 0);
          setLoadError(false);
        }}
        onDurationChange={(event) => setActualDuration(Number.isFinite(event.currentTarget.duration) ? event.currentTarget.duration : 0)}
        onPlay={() => setPlaying(true)}
        onPause={() => setPlaying(false)}
        onEnded={() => setPlaying(false)}
        onError={() => setLoadError(true)}
      />
      <button className="audio-play" type="button" aria-label={playing ? `暂停${label}` : `播放${label}`} onClick={() => void togglePlayback()}>
        {playing ? <Pause size={14} fill="currentColor" /> : <Play size={14} fill="currentColor" />}
      </button>
      <span className="audio-clock">{formatAudioTime(currentTime)}</span>
      <input
        className="audio-seek"
        type="range"
        min={0}
        max={Math.max(duration, 0.1)}
        step={0.1}
        value={Math.min(currentTime, Math.max(duration, 0.1))}
        style={{ '--audio-progress': `${duration ? Math.min(100, (currentTime / duration) * 100) : 0}%` } as React.CSSProperties}
        aria-label={`${label}播放进度`}
        onChange={seek}
      />
      <span className="audio-clock audio-total">{formatAudioTime(duration)}</span>
      <button className={`audio-mute ${muted ? 'is-muted' : ''}`} type="button" aria-label={muted ? `取消静音${label}` : `静音${label}`} onClick={toggleMute}>
        {muted ? <VolumeX size={14} /> : <Volume2 size={14} />}
      </button>
      {loadError && <span className="audio-error">音频加载失败</span>}
    </div>
  );
}
