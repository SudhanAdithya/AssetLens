import { useEffect, useMemo, useState } from "react";
import { MapContainer, TileLayer, CircleMarker, Circle, Polyline, Polygon, GeoJSON, Tooltip, useMap } from "react-leaflet";
import { api, money, BAND_COLOR } from "./api";

function FitTo({ points, trigger }) {
  const map = useMap();
  useEffect(() => {
    if (points && points.length > 1) map.fitBounds(points, { padding: [30, 30], maxZoom: 7 });
  }, [trigger]); // eslint-disable-line react-hooks/exhaustive-deps
  return null;
}

const polyPositions = (geom) => {
  if (!geom) return [];
  const ring = (r) => r.map(([lon, lat]) => [lat, lon]);
  if (geom.type === "Polygon") return [geom.coordinates.map(ring)];
  if (geom.type === "MultiPolygon") return geom.coordinates.map((p) => p.map(ring));
  return [];
};

let statesCache = null;

export default function MapView({ assets, hazard, event, onSelect, selectedId, showLayer = true, height = 540 }) {
  const [layer, setLayer] = useState(null);
  const [states, setStates] = useState(statesCache);
  useEffect(() => {
    if (statesCache) return;
    api.states().then((g) => { statesCache = g; setStates(g); }).catch(() => {});
  }, []);
  useEffect(() => {
    if (!showLayer) return;
    let live = true;
    api.counties(hazard).then((g) => live && setLayer(g)).catch(() => live && setLayer(null));
    return () => { live = false; };
  }, [hazard, showLayer]);

  const placed = useMemo(() => assets.filter((a) => a.lat != null && a.status === "accepted" && a.current !== false), [assets]);
  const maxShare = useMemo(() => Math.max(1, ...placed.map((a) => a.fund_share_usd || 0)), [placed]);
  const hitIds = useMemo(() => new Set((event?.hits || []).map((h) => h.asset_id)), [event]);
  const maybeIds = useMemo(() => new Set((event?.possible || []).map((h) => h.asset_id)), [event]);
  const sc = event?.scenario;
  const fitPoints = useMemo(() => {
    if (sc?.track?.length > 1) return sc.track;
    if (sc?.polygon) return polyPositions(sc.polygon).flat(2);
    return null;
  }, [sc]);

  return (
    <MapContainer center={[37.5, -96]} zoom={4} scrollWheelZoom className="map" style={{ height }}>
      <TileLayer
        attribution='&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> contributors &copy; <a href="https://carto.com/attributions">CARTO</a>'
        url="https://{s}.basemaps.cartocdn.com/light_all/{z}/{x}/{y}{r}.png"
      />
      {states && (
        <GeoJSON data={states} interactive={false}
          style={() => ({ color: "#9aa5ab", weight: 0.8, fillColor: "#ffffff", fillOpacity: 0.35 })} />
      )}
      {showLayer && layer && (
        <GeoJSON
          key={hazard + layer.features.length}
          data={layer}
          style={(f) => ({ color: "transparent", weight: 0, fillColor: BAND_COLOR[f.properties.band],
            fillOpacity: f.properties.band === "high" ? 0.22 : 0.1 })}
          onEachFeature={(f, l) => l.bindTooltip(
            `${f.properties.name}, ${f.properties.state}: ${hazard} ${f.properties.band} ` +
            `(${f.properties.percentile}th percentile of FEMA loss rate)`, { sticky: true })}
        />
      )}
      {sc?.polygon && polyPositions(sc.polygon).map((p, i) => (
        <Polygon key={i} positions={p} pathOptions={{ color: "#1F5F8B", weight: 2, fillOpacity: 0.12 }} />
      ))}
      {sc?.track?.length > 1 && (
        <Polyline positions={sc.track} pathOptions={{ color: "#1F5F8B", weight: 3, dashArray: "6 6" }} />
      )}
      {sc?.track?.length === 1 && sc.zones.slice().reverse().map((z) => (
        <Circle key={z.name} center={sc.track[0]} radius={z.radius_km * 1000}
          pathOptions={{ color: "#1F5F8B", weight: 1, fillOpacity: 0.08 }} />
      ))}
      {placed.filter((a) => a.location_radius_km > 15).map((a) => (
        <Circle key={`u-${a.asset_id}`} center={[a.lat, a.lon]} radius={a.location_radius_km * 1000}
          pathOptions={{ color: "#5f6b72", weight: 1, dashArray: "3 5", fill: false }} />
      ))}
      {placed.map((a) => {
        const band = a.risk.bands[hazard];
        const hit = hitIds.has(a.asset_id);
        const dim = event && !hit && !maybeIds.has(a.asset_id);
        return (
          <CircleMarker
            key={a.asset_id}
            center={[a.lat, a.lon]}
            radius={5 + 13 * Math.sqrt((a.fund_share_usd || 0) / maxShare)}
            pathOptions={{
              color: a.asset_id === selectedId ? "#1F5F8B" : hit ? "#111" : "#1B2A33",
              weight: a.asset_id === selectedId || hit ? 3 : 1,
              fillColor: BAND_COLOR[band], fillOpacity: dim ? 0.25 : 0.85,
            }}
            eventHandlers={{ click: () => onSelect && onSelect(a) }}
          >
            <Tooltip direction="top">
              <strong>{a.asset_name}</strong><br />
              {a.city}, {a.state} · {money(a.fund_share_usd)} fund share<br />
              {hazard}: {band}
            </Tooltip>
          </CircleMarker>
        );
      })}
      {fitPoints && <FitTo points={fitPoints} trigger={sc?.id} />}
    </MapContainer>
  );
}
