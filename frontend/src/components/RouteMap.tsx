import React, { useEffect, useRef, useState } from 'react'
import L from 'leaflet'

interface Point {
  latitude: number
  longitude: number
  label?: string
}

interface RouteMapProps {
  center?: [number, number]
  points?: Point[]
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

export const RouteMap: React.FC<RouteMapProps> = ({
  center = [31.2304, 121.4737],
  points = [],
  height = '280px',
  zoom = 13,
}) => {
  const containerRef = useRef<HTMLDivElement>(null)
  const mapRef = useRef<L.Map | null>(null)
  const layerGroupRef = useRef<L.LayerGroup | null>(null)
  const tileRef = useRef<L.TileLayer | null>(null)
  const [tileKey, setTileKey] = useState<'amap' | 'amap_sat'>('amap')

  useEffect(() => {
    if (!containerRef.current || mapRef.current) return
    const map = L.map(containerRef.current, {
      center,
      zoom,
      zoomControl: true,
      attributionControl: false,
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
    if (!map || !group) return
    group.clearLayers()

    if (points.length >= 2) {
      const latlngs: [number, number][] = points.map((p) => [p.latitude, p.longitude])
      L.polyline(latlngs, { color: '#D4FF00', weight: 4, opacity: 0.92 }).addTo(group)

      const start = latlngs[0]
      const end = latlngs[latlngs.length - 1]
      L.circleMarker(start, { radius: 6, color: '#10b981', fillColor: '#10b981', fillOpacity: 1 })
        .bindPopup('起点')
        .addTo(group)
      L.circleMarker(end, { radius: 7, color: '#D4FF00', fillColor: '#0B0E11', weight: 3, fillOpacity: 1 })
        .bindPopup('终点')
        .addTo(group)

      map.fitBounds(L.latLngBounds(latlngs), { padding: [28, 28] })
    } else if (points.length === 1) {
      const pt: [number, number] = [points[0].latitude, points[0].longitude]
      L.circleMarker(pt, { radius: 9, color: '#D4FF00', fillColor: '#D4FF00', fillOpacity: 0.35, weight: 2.5 })
        .bindPopup(points[0].label || '车辆当前位置')
        .addTo(group)
      L.circleMarker(pt, { radius: 4, color: '#0B0E11', fillColor: '#D4FF00', fillOpacity: 1 }).addTo(group)
      map.setView(pt, zoom)
    } else {
      map.setView(center, zoom)
    }
    const t = setTimeout(() => {
      map.invalidateSize()
      if (points.length >= 2) {
        const latlngs: [number, number][] = points.map((p) => [p.latitude, p.longitude])
        map.fitBounds(L.latLngBounds(latlngs), { padding: [28, 28] })
      }
    }, 120)
    return () => clearTimeout(t)
  }, [points, center[0], center[1], zoom])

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
