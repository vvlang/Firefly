import React from 'react'
import { Activity, BarChart3, BatteryCharging, Car, Route, Settings } from 'lucide-react'

export type NavTab = 'dashboard' | 'trips' | 'energy' | 'analytics' | 'settings'

interface LayoutProps {
  active: NavTab
  onChange: (tab: NavTab) => void
  vehicleName: string
  children: React.ReactNode
}

const ITEMS: { key: NavTab; label: string; icon: React.ReactNode }[] = [
  { key: 'dashboard', label: '车况总览', icon: <Car className="w-4 h-4" /> },
  { key: 'trips', label: '行程轨迹', icon: <Route className="w-4 h-4" /> },
  { key: 'energy', label: '充电换电', icon: <BatteryCharging className="w-4 h-4" /> },
  { key: 'analytics', label: '能耗分析', icon: <BarChart3 className="w-4 h-4" /> },
  { key: 'settings', label: '系统设置', icon: <Settings className="w-4 h-4" /> },
]

export const Layout: React.FC<LayoutProps> = ({ active, onChange, vehicleName, children }) => {
  return (
    <div className="min-h-screen bg-[#0B0E11] text-slate-100 flex flex-col md:flex-row">
      {/* Desktop Sidebar */}
      <aside className="hidden md:flex md:w-60 md:flex-col border-r border-slate-800/80 bg-[#0E1217] p-4 shrink-0">
        <div className="flex items-center gap-2.5 px-2 py-2 mb-6">
          <div className="w-9 h-9 rounded-xl bg-[#D4FF00] text-black flex items-center justify-center font-black text-lg shadow-lg shadow-[#D4FF00]/20">
            fy
          </div>
          <div className="min-w-0">
            <div className="font-bold text-base tracking-tight text-white">FireflyMate</div>
            <div className="text-xs text-slate-400 truncate">{vehicleName}</div>
          </div>
        </div>
        <nav className="space-y-1.5 flex-1">
          {ITEMS.map((item) => {
            const isAct = active === item.key
            return (
              <button
                key={item.key}
                onClick={() => onChange(item.key)}
                className={`w-full flex items-center gap-3 px-3.5 py-2.5 rounded-xl text-sm font-medium transition ${
                  isAct
                    ? 'bg-[#D4FF00] text-black shadow-md shadow-[#D4FF00]/15'
                    : 'text-slate-300 hover:bg-slate-800/70 hover:text-white'
                }`}
              >
                {item.icon}
                {item.label}
              </button>
            )
          })}
        </nav>
        <div className="mt-auto pt-4 border-t border-slate-800/80 px-2 space-y-1 text-[11px] text-slate-500">
          <div className="flex items-center gap-1.5">
            <Activity className="w-3.5 h-3.5 text-[#D4FF00]" />
            <span>fnOS 私有化部署版</span>
          </div>
          <div className="text-slate-600">© 2026 AIYeon · by vvlang</div>
        </div>
      </aside>

      {/* Main Content */}
      <main className="flex-1 min-w-0 pb-20 md:pb-8">
        <div className="max-w-7xl mx-auto px-4 sm:px-6 py-5 sm:py-6">{children}</div>
      </main>

      {/* Mobile Bottom Nav */}
      <nav className="md:hidden fixed bottom-0 inset-x-0 bg-[#0E1217]/95 backdrop-blur border-t border-slate-800 flex justify-around py-2 z-50">
        {ITEMS.map((item) => {
          const isAct = active === item.key
          return (
            <button
              key={item.key}
              onClick={() => onChange(item.key)}
              className={`flex flex-col items-center gap-1 px-2 py-1 text-[11px] font-medium ${
                isAct ? 'text-[#D4FF00]' : 'text-slate-400'
              }`}
            >
              {item.icon}
              <span>{item.label}</span>
            </button>
          )
        })}
      </nav>
    </div>
  )
}
