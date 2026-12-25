import React, { useEffect, useRef, useState } from 'react'
import L from 'leaflet'
import { FootprintTrack, VisitedCity } from '../types'

interface Point {
  latitude: number
  longitude: number
  label?: string
}

interface RouteMapProps {
  center?: [number, number]
  points?: Point[]
  tracks?: FootprintTrack[]
  cityMarkers?: VisitedCity[]
  onSelectTrip?: (tripId: number) => void
  height?: string
  zoom?: number
}

const TILE_LAYERS = {
  amap: {
    name: '高德地图',
    url: 'https://webrd0{s}.is.autonavi.com/appmaptile?lang=zh_cn&size=1&scale=1&style=8&x={x}&y={y}&z={z}',
    subdomains: ['1', '2', '3', '4'],
  },
  amap_sat: {
    name: '高德卫星',
    url: 'https://webst0{s}.is.autonavi.com/appmaptile?style=6&x={x}&y={y}&z={z}',
    subdomains: ['1', '2', '3', '4'],
  },
}

const escapeHtml = (s: string) =>
  s
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;')

export const RouteMap: React.FC<RouteMapProps> = ({
  center = [31.2304, 121.4737],
  points = [],
  tracks,
  cityMarkers = [],
  onSelectTrip,
  height = '280px',
  zoom = 13,
}) => {
  const containerRef = useRef<HTMLDivElement>(null)
  const mapRef = useRef<L.Map | null>(null)
  const layerGroupRef = useRef<L.LayerGroup | null>(null)
  const tileRef = useRef<L.TileLayer | null>(null)
  const canvasRendererRef = useRef<L.Canvas | null>(null)
  const onSelectTripRef = useRef(onSelectTrip)
  const [tileKey, setTileKey] = useState<'amap' | 'amap_sat'>('amap')

  onSelectTripRef.current = onSelectTrip

  useEffect(() => {
    if (!containerRef.current || mapRef.current) return
    const renderer = L.canvas({ padding: 0.5 })
    canvasRendererRef.current = renderer
    const map = L.map(containerRef.current, {
      center,
      zoom,
      zoomControl: true,
      attributionControl: false,
      preferCanvas: true,
    })
    const cfg = TILE_LAYERS[tileKey]
    tileRef.current = L.tileLayer(cfg.url, { subdomains: cfg.subdomains, maxZoom: 18 }).addTo(map)
    layerGroupRef.current = L.layerGroup().addTo(map)
    mapRef.current = map

    return () => {
      map.remove()
      mapRef.current = null
    }
  }, [])

  useEffect(() => {
    const map = mapRef.current
    if (!map) return
    if (tileRef.current) tileRef.current.remove()
    const cfg = TILE_LAYERS[tileKey]
    tileRef.current = L.tileLayer(cfg.url, { subdomains: cfg.subdomains, maxZoom: 18 }).addTo(map)
  }, [tileKey])

  useEffect(() => {
    const map = mapRef.current
    const group = layerGroupRef.current
    const renderer = canvasRendererRef.current || undefined
    if (!map || !group) return
    group.clearLayers()

    let bounds: L.LatLngBounds | null = null

    if (tracks !== undefined) {
      // 多行程轨迹足迹模式
      const allBounds = L.latLngBounds([])
      const total = tracks.length
      // 轨迹越多透明度略降，叠加出“常走路线高亮”的热力效果
      const baseOpacity = total > 80 ? 0.45 : total > 20 ? 0.62 : 0.82
      const baseWeight = total > 80 ? 2.5 : 3.2

      tracks.forEach((tr) => {
        if (!tr.points || tr.points.length < 2) return
        const line = L.polyline(tr.points, {
          renderer,
          color: '#D4FF00',
          weight: baseWeight,
          opacity: baseOpacity,
        }).addTo(group)

        tr.points.forEach((pt) => allBounds.extend(pt))

        line.on('mouseover', () => {
          line.setStyle({ color: '#38BDF8', weight: 5, opacity: 1 })
          line.bringToFront()
        })
        line.on('mouseout', () => {
          line.setStyle({ color: '#D4FF00', weight: baseWeight, opacity: baseOpacity })
        })

        const dateLabel = (tr.started_at || '').replace('T', ' ').slice(0, 16)
        const routeText = `${escapeHtml(tr.start_address || '起点')} → ${escapeHtml(tr.end_address || '终点')}`
        const popupEl = document.createElement('div')
        popupEl.style.fontSize = '12px'
        popupEl.style.lineHeight = '1.5'
        popupEl.innerHTML = `
          <div style="font-weight:600;margin-bottom:2px;">${routeText}</div>
          <div style="color:#64748b;margin-bottom:4px;">${escapeHtml(dateLabel)} · ${tr.distance_km} km · ${Math.round(tr.duration_min)} min</div>
        `
        if (onSelectTripRef.current) {
          const btn = document.createElement('button')
          btn.textContent = '查看该行程详情'
          btn.style.cssText =
            'background:#0f172a;color:#D4FF00;border:none;border-radius:6px;padding:3px 8px;font-size:11px;font-weight:600;cursor:pointer;'
          btn.onclick = () => {
            map.closePopup()
            onSelectTripRef.current?.(tr.trip_id)
          }
          popupEl.appendChild(btn)
        }
        line.bindPopup(popupEl)
      })

      // 城市足迹标记点
      cityMarkers.forEach((cm) => {
        const pt: [number, number] = [cm.lat, cm.lng]
        allBounds.extend(pt)
        L.circleMarker(pt, {
          renderer,
          radius: 6,
          color: '#0B0E11',
          weight: 2,
          fillColor: '#38BDF8',
          fillOpacity: 0.92,
        })
          .bindTooltip(`${cm.city}（${cm.visit_count} 次）`, {
            direction: 'top',
            offset: [0, -6],
          })
          .addTo(group)
      })

      if (allBounds.isValid()) {
        bounds = allBounds
        map.fitBounds(allBounds, { padding: [32, 32] })
      } else {
        map.setView(center, zoom)
      }
    } else if (points.length >= 2) {
      const latlngs: [number, number][] = points.map((p) => [p.latitude, p.longitude])
      L.polyline(latlngs, { renderer, color: '#D4FF00', weight: 4, opacity: 0.92 }).addTo(group)

      const start = latlngs[0]
      const end = latlngs[latlngs.length - 1]
      L.circleMarker(start, { renderer, radius: 6, color: '#10b981', fillColor: '#10b981', fillOpacity: 1 })
        .bindPopup('起点')
        .addTo(group)
      L.circleMarker(end, { renderer, radius: 7, color: '#D4FF00', fillColor: '#0B0E11', weight: 3, fillOpacity: 1 })
        .bindPopup('终点')
        .addTo(group)

      bounds = L.latLngBounds(latlngs)
      map.fitBounds(bounds, { padding: [28, 28] })
    } else if (points.length === 1) {
      const pt: [number, number] = [points[0].latitude, points[0].longitude]
      L.circleMarker(pt, { renderer, radius: 9, color: '#D4FF00', fillColor: '#D4FF00', fillOpacity: 0.35, weight: 2.5 })
        .bindPopup(points[0].label || '车辆当前位置')
        .addTo(group)
      L.circleMarker(pt, { renderer, radius: 4, color: '#0B0E11', fillColor: '#D4FF00', fillOpacity: 1 }).addTo(group)
      map.setView(pt, zoom)
    } else {
      map.setView(center, zoom)
    }

    const t = setTimeout(() => {
      map.invalidateSize()
      if (bounds && bounds.isValid()) {
        map.fitBounds(bounds, { padding: [28, 28] })
      }
    }, 120)
    return () => clearTimeout(t)
  }, [points, tracks, cityMarkers, center[0], center[1], zoom])

  return (
    <div className="relative rounded-xl overflow-hidden border border-slate-800" style={{ height }}>
      <div ref={containerRef} className="w-full h-full z-0" />
      <button
        onClick={() => setTileKey((k) => (k === 'amap' ? 'amap_sat' : 'amap'))}
        className="absolute top-2.5 right-2.5 z-[400] px-2.5 py-1 text-xs rounded-lg bg-[#0B0E11]/85 text-slate-200 border border-slate-700 hover:border-[#D4FF00] transition"
      >
        {tileKey === 'amap' ? '切换卫星图' : '切换标准图'}
      </button>
    </div>
  )
}
