import React from 'react'

const STATE_META: Record<string, { label: string; dot: string; bg: string; text: string }> = {
  driving: { label: '行驶中', dot: 'bg-[#D4FF00]', bg: 'bg-[#D4FF00]/15', text: 'text-[#D4FF00]' },
  charging: { label: '充电中', dot: 'bg-sky-400', bg: 'bg-sky-400/15', text: 'text-sky-300' },
  swapping: { label: '换电中', dot: 'bg-emerald-400', bg: 'bg-emerald-400/15', text: 'text-emerald-300' },
  parked: { label: '驻车待机', dot: 'bg-slate-400', bg: 'bg-slate-700/60', text: 'text-slate-200' },
  asleep: { label: '深度休眠', dot: 'bg-indigo-400', bg: 'bg-indigo-500/20', text: 'text-indigo-200' },
  offline: { label: '车辆离线', dot: 'bg-rose-400', bg: 'bg-rose-500/20', text: 'text-rose-200' },
}

export const StatusBadge: React.FC<{ state?: string }> = ({ state = 'parked' }) => {
  const m = STATE_META[state] || STATE_META.parked
  return (
    <span className={`inline-flex items-center gap-1.5 px-2.5 py-1 rounded-full text-xs font-medium ${m.bg} ${m.text}`}>
      <span className={`w-1.5 h-1.5 rounded-full ${m.dot} ${state === 'driving' || state === 'charging' ? 'animate-pulse' : ''}`} />
      {m.label}
    </span>
  )
}
