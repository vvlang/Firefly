import React, { useEffect, useState } from 'react'
import { api } from './api/client'
import { Layout, NavTab } from './components/Layout'
import { Analytics } from './pages/Analytics'
import { Dashboard } from './pages/Dashboard'
import { Energy } from './pages/Energy'
import { Settings } from './pages/Settings'
import { Trips } from './pages/Trips'
import { VehicleStatusResponse } from './types'

export default function App() {
  const [tab, setTab] = useState<NavTab>('dashboard')
  const [statusData, setStatusData] = useState<VehicleStatusResponse | null>(null)

  const fetchStatus = async () => {
    try {
      const res = await api.getStatus()
      setStatusData(res)
    } catch {
      // ignore initial transient error
    }
  }

  useEffect(() => {
    fetchStatus()
    const timer = setInterval(fetchStatus, 15000)
    return () => clearInterval(timer)
  }, [])

  return (
    <Layout active={tab} onChange={setTab} vehicleName={statusData?.vehicle_name || '我的萤火虫 firefly'}>
      {tab === 'dashboard' && (
        <Dashboard data={statusData} onRefresh={fetchStatus} onGoSettings={() => setTab('settings')} />
      )}
      {tab === 'trips' && <Trips />}
      {tab === 'energy' && <Energy />}
      {tab === 'analytics' && <Analytics />}
      {tab === 'settings' && <Settings onUpdated={fetchStatus} />}
    </Layout>
  )
}
