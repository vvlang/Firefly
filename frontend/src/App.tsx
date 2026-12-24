import React, { useCallback, useEffect, useState } from 'react'
import { api, AuthError, getAccessToken } from './api/client'
import { Layout, NavTab } from './components/Layout'
import { Analytics } from './pages/Analytics'
import { Dashboard } from './pages/Dashboard'
import { Energy } from './pages/Energy'
import { Settings } from './pages/Settings'
import { TokenGate } from './components/TokenGate'
import { Trips } from './pages/Trips'
import { VehicleStatusResponse } from './types'

export default function App() {
  const [tab, setTab] = useState<NavTab>('dashboard')
  const [statusData, setStatusData] = useState<VehicleStatusResponse | null>(null)
  const [authed, setAuthed] = useState<boolean>(() => !!getAccessToken())
  const [authMessage, setAuthMessage] = useState<string>('')

  const fetchStatus = useCallback(async () => {
    try {
      const res = await api.getStatus()
      setStatusData(res)
      setAuthed(true)
    } catch (err: any) {
      if (err instanceof AuthError) {
        // 首次进入（还没填过令牌）不算错误，不打扰用户
        if (getAccessToken()) {
          setAuthed(false)
          setAuthMessage('访问令牌无效或已失效，请重新输入。')
        } else {
          setAuthed(false)
          setAuthMessage('')
        }
      }
    }
  }, [])

  useEffect(() => {
    fetchStatus()
    const timer = setInterval(fetchStatus, 15000)
    return () => clearInterval(timer)
  }, [fetchStatus])

  if (!authed) {
    return (
      <TokenGate
        message={authMessage}
        onAuthenticated={() => {
          setAuthMessage('')
          setAuthed(true)
          fetchStatus()
        }}
      />
    )
  }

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
