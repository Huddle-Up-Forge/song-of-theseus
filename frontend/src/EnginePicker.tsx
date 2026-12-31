import { AudioLines, Check, Download, LoaderCircle } from 'lucide-react';
import type { SetupModels, SingingEngine } from './types';

type Props = {
  current: SingingEngine;
  setup: SetupModels | null;
  midi?: boolean;
  busy: boolean;
  switching: boolean;
  onSelect: (engine: SingingEngine) => Promise<void>;
  onSetup: () => void;
};

export function EnginePicker({ current = 'plus', setup, midi, busy, switching, onSelect, onSetup }: Props) {
  const hint = current === 'soulx'
    ? midi ? '按 MIDI 音符和时值演唱' : '提取原唱音高，估算逐字时长'
    : midi ? '用 MIDI 合成旋律引导演唱' : '用原唱旋律引导演唱';
  return <section className="engine-picker" aria-label="歌声引擎">
    <strong><AudioLines size={16} />歌声引擎</strong>
    <div className="engine-options" role="group" aria-label="选择当前工作区的歌声引擎">
      {(['plus', 'soulx'] as const).map(engine => {
        const model = setup?.models.find(item => item.id === (engine === 'plus' ? 'singing' : 'soulx'));
        const missing = model?.ready === false;
        const selected = current === engine;
        const name = engine === 'plus' ? 'YingMusic Plus' : 'SoulX-Singer';
        return <button key={engine} type="button" aria-pressed={selected}
          disabled={busy || switching || (selected && !missing)}
          onClick={() => missing ? onSetup() : void onSelect(engine)}>
          {selected && <Check size={14} />}{name}{missing && <><Download size={12} />安装</>}
        </button>;
      })}
    </div>
    <small>{switching ? <><LoaderCircle size={13} className="spin" />正在切换…</> : hint}</small>
    <span>按工作区保存 · 两套引擎分别缓存</span>
  </section>;
}
