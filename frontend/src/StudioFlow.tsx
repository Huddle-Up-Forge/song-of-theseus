import { useEffect, useState } from 'react';
import { ArrowRight, Check, FileMusic, ListMusic, Mic2, SlidersHorizontal, Waves } from 'lucide-react';
import type { MidiProject, Project, VoiceProject } from './types';

type Stage = 'edit' | 'render' | 'convert' | 'mix';
type StudioProject = Project | MidiProject | VoiceProject;

export function useStudioFlow(project: StudioProject | null, initial: Stage = 'edit') {
  const [stage, setStage] = useState<Stage>(initial);
  const [converted, setConverted] = useState(false);
  const conversion = project?.voice_conversion;
  const engine = project && 'singing_engine' in project ? project.singing_engine : null;
  const last = project?.last_generation;
  useEffect(() => { setStage(initial); }, [project?.id, initial]);
  useEffect(() => {
    setConverted(Boolean(conversion && (!last || last.voice_conversion_id === conversion.id ||
      Date.parse(conversion.created_at) > Date.parse(last.created_at))));
  }, [project?.id, engine, conversion?.id, last?.created_at]);

  function go(next: Stage, useConversion?: boolean) {
    if (useConversion !== undefined) setConverted(useConversion);
    if (stage === next) return;
    document.querySelectorAll<HTMLAudioElement>('.studio-stage audio').forEach(audio => audio.pause());
    setStage(next);
    document.querySelector('.studio-flow')?.scrollIntoView({ block: 'nearest' });
  }
  return { stage, go, converted: Boolean(conversion && converted), setConverted };
}

type Flow = ReturnType<typeof useStudioFlow>;
type Mode = 'rewrite' | 'midi' | 'voice';
const stages = {
  edit: { title: '逐句编辑', hint: '歌词与时间', icon: ListMusic },
  render: { title: '生成人声', hint: '原唱音色', icon: Waves },
  convert: { title: '歌手换声', hint: '可选 · So-VITS-SVC', icon: Mic2 },
  mix: { title: '混音导出', hint: '伴奏与成品', icon: SlidersHorizontal },
};

export function StudioFlow({ flow, mode, ready, voice, mixed, count, onLeaveEdit }: {
  flow: Flow; mode: Mode; ready: boolean; voice?: string; mixed: boolean; count?: number; onLeaveEdit?: () => void;
}) {
  const nodes: Stage[] = mode === 'voice' ? ['convert', 'mix'] : ['edit', 'render', 'convert', 'mix'];
  return <nav className="studio-flow" aria-label="制作流程">
    {nodes.map((id, i) => {
      const node = stages[id];
      const Icon = id === 'edit' && mode === 'midi' ? FileMusic : node.icon;
      const done = { edit: ready, render: ready, convert: Boolean(voice), mix: mixed }[id];
      const info = {
        edit: count ? count + (mode === 'midi' ? ' 个乐句' : ' 句歌词') : node.hint,
        render: ready ? '人声已就绪' : mode === 'midi' ? '固定基础音色' : node.hint,
        convert: voice || node.hint,
        mix: mixed ? '已有成品' : node.hint,
      }[id];
      return <button type="button" key={id} className="studio-node" aria-current={flow.stage === id ? 'step' : undefined}
        onClick={() => { if (flow.stage === 'edit' && id !== 'edit') onLeaveEdit?.(); flow.go(id); }}>
        <span className="node-icon"><Icon size={18} /></span>
        <span className="node-copy"><b>{mode === 'midi' && id === 'edit' ? '旋律填词' : node.title}</b><small>{info}</small></span>
        <span className={done ? 'node-done' : 'node-number'}>{done ? <Check size={15} /> : '0' + (i + 1)}</span>
      </button>;
    })}
  </nav>;
}

export function FlowNext({ flow, ready, voice, base = '原声', onLeaveEdit, convertedOnly }: {
  flow: Flow; ready: boolean; voice?: string; base?: string; onLeaveEdit?: () => void; convertedOnly?: boolean;
}) {
  if (flow.stage === 'mix') return null;
  return <div className="flow-actions">
    {flow.stage === 'edit'
      ? <button className="button button-primary" onClick={() => { onLeaveEdit?.(); flow.go('render'); }}>下一步 · 生成人声 <ArrowRight size={15} /></button>
      : ready && <>
        {!convertedOnly && <button className="button button-quiet" onClick={() => flow.go('mix', false)}>保留{base}，直接混音</button>}
        {flow.stage === 'render'
          ? <button className="button button-primary" onClick={() => flow.go('convert')}>选择歌手换声 <ArrowRight size={15} /></button>
          : voice && <button className="button button-primary" onClick={() => flow.go('mix', true)}>用换声人声混音 <ArrowRight size={15} /></button>}
      </>}
  </div>;
}

export function MixSource({ flow, voice, base, disabled, convertedOnly = false }: {
  flow: Flow; voice?: string; base: string; disabled: boolean; convertedOnly?: boolean;
}) {
  return <div className="mix-source" role="group" aria-label="混音人声">
    <span>人声轨</span>
    {!convertedOnly && <button aria-pressed={!flow.converted} disabled={disabled} onClick={() => flow.setConverted(false)}><Waves size={15} />{base}</button>}
    {voice ? <button aria-pressed={flow.converted} disabled={disabled} onClick={() => flow.setConverted(true)}><Mic2 size={15} />换声 · {voice}</button>
      : <button onClick={() => flow.go('convert')}>去换声 <ArrowRight size={14} /></button>}
  </div>;
}

export function RenderRequired({ flow, legacy, pending }: { flow: Flow; legacy?: boolean; pending?: boolean }) {
  return <div className="panel render-required">
    <Waves size={20} /><span>{legacy ? '旧版使用了外部歌手。请重新生成人声，再换声或混音。'
      : pending ? '后处理设置已变化，请先更新人声。' : '请先拼接整轨人声。'}</span>
    <button className="button button-quiet" onClick={() => flow.go('render')}>前往生成人声 <ArrowRight size={14} /></button>
  </div>;
}

export function FlowGuide({ midi = false }: { midi?: boolean }) {
  return <div className="panel explainer-panel">
    <div className="step-chip">WORKFLOW <span>4 STEPS</span></div>
    <h3>从{midi ? '旋律' : '原曲'}到成品</h3>
    <div className="flow-list">{(Object.keys(stages) as Stage[]).map((id, i) => {
      const { title, icon: Icon } = stages[id];
      const hint = {
        edit: midi ? '听旋律，按乐句填词' : '分离音轨，校对歌词和时间',
        render: midi ? '固定基础音色，按旋律拼接' : '沿用原唱，逐句重唱并处理人声',
        convert: '可选，用 So-VITS-SVC 更换音色',
        mix: '调整伴奏音量，导出 WAV',
      }[id];
      return <div className="flow-step" key={id}><span className="flow-number">0{i + 1}</span>
        <div><b>{midi && id === 'edit' ? '旋律填词' : title}</b><small>{hint}</small></div><Icon size={17} /></div>;
    })}</div>
  </div>;
}
