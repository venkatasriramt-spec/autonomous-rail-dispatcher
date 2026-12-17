import React, { useEffect, useMemo, useState } from 'react';
import {
  ArrowUpDown,
  ChevronLeft,
  ChevronRight,
  MapPin,
  Search,
  X,
} from 'lucide-react';
import Footer from '../components/Footer';
import './QueryPage.css';

const TABS = [
  { id: 'services', label: 'Services Directory' },
  { id: 'station', label: 'Station Schedule Board' },
  { id: 'rakes', label: 'Physical Rakes Roster' },
  { id: 'rolling-stock', label: 'Rolling Stock Specs' },
];

export default function QueryPage() {
  const [activeTab, setActiveTab] = useState('services');

  // Services state (true server-side pagination & sorting)
  const [services, setServices] = useState([]);
  const [svcTotal, setSvcTotal] = useState(0);
  const [corridors, setCorridors] = useState([]);
  const [serviceClasses, setServiceClasses] = useState([]);
  const [svcDay, setSvcDay] = useState('mon');
  const [svcClass, setSvcClass] = useState('all');
  const [svcType, setSvcType] = useState('all');
  const [svcCorridor, setSvcCorridor] = useState('all');
  const [svcSearch, setSvcSearch] = useState('');
  const [debouncedSvcSearch, setDebouncedSvcSearch] = useState('');
  const [svcSort, setSvcSort] = useState({ key: 'departure_sec', dir: 'asc' });
  const [svcPage, setSvcPage] = useState(1);
  const [pageSize, setPageSize] = useState(25);
  const [selectedService, setSelectedService] = useState(null);

  // Station board state (lazy loaded only when tab is opened)
  const [stations, setStations] = useState([]);
  const [selectedStationId, setSelectedStationId] = useState('Capital_Central_EW');
  const [stationSearch, setStationSearch] = useState('');
  const [stationDay, setStationDay] = useState('mon');
  const [stationBoard, setStationBoard] = useState([]);
  const [boardTotal, setBoardTotal] = useState(0);
  const [stationInfo, setStationInfo] = useState(null);
  const [boardPage, setBoardPage] = useState(1);

  // Rakes state (lazy loaded only when tab is opened)
  const [rakes, setRakes] = useState([]);
  const [rakesTotal, setRakesTotal] = useState(0);
  const [rakeSearch, setRakeSearch] = useState('');
  const [debouncedRakeSearch, setDebouncedRakeSearch] = useState('');
  const [rakeTypeFilter, setRakeTypeFilter] = useState('all');
  const [rakePage, setRakePage] = useState(1);
  const [expandedRake, setExpandedRake] = useState(null);
  const [rakeServicesCache, setRakeServicesCache] = useState({});
  const [loadingRakeId, setLoadingRakeId] = useState(null);

  // Rolling stock state (lazy loaded only when needed)
  const [rollingStock, setRollingStock] = useState([]);
  const [loading, setLoading] = useState(false);

  // Debounce search inputs (250ms) to avoid SQLite queries on every keystroke
  useEffect(() => {
    const timer = setTimeout(() => {
      setDebouncedSvcSearch(svcSearch.trim());
    }, 250);
    return () => clearTimeout(timer);
  }, [svcSearch]);

  useEffect(() => {
    const timer = setTimeout(() => {
      setDebouncedRakeSearch(rakeSearch.trim());
    }, 250);
    return () => clearTimeout(timer);
  }, [rakeSearch]);

  // Fetch filter dropdown metadata once when Services tab is active
  useEffect(() => {
    if (activeTab !== 'services' || corridors.length > 0) return;
    fetch('/api/timetable/filters')
      .then((r) => r.json())
      .then((d) => {
        if (d.corridors) setCorridors(d.corridors);
        if (d.service_classes) setServiceClasses(d.service_classes);
      })
      .catch(() => {});
  }, [activeTab, corridors.length]);

  // Lazy load stations only when Station tab is opened
  useEffect(() => {
    if (activeTab !== 'station' || stations.length > 0) return;
    fetch('/api/network/stations')
      .then((r) => r.json())
      .then((d) => {
        const list = (d.stations || []).slice().sort((a, b) => a.name.localeCompare(b.name));
        setStations(list);
      })
      .catch(() => {});
  }, [activeTab, stations.length]);

  // Lazy load rolling stock only when Rakes or Rolling Stock tab is opened
  useEffect(() => {
    if ((activeTab !== 'rakes' && activeTab !== 'rolling-stock') || rollingStock.length > 0) {
      return;
    }
    fetch('/api/timetable/rolling-stock')
      .then((r) => r.json())
      .then((d) => setRollingStock(d.rolling_stock || []))
      .catch(() => {});
  }, [activeTab, rollingStock.length]);

  // Server-side paginated query for Services
  useEffect(() => {
    if (activeTab !== 'services') return;
    let active = true;
    setLoading(true);
    const params = new URLSearchParams({
      day: svcDay,
      sort_by: svcSort.key,
      sort_dir: svcSort.dir,
      page: String(svcPage),
      page_size: String(pageSize),
    });
    if (svcClass !== 'all') params.set('service_class', svcClass);
    if (svcType !== 'all') params.set('service_type', svcType);
    if (svcCorridor !== 'all') params.set('corridor', svcCorridor);
    if (debouncedSvcSearch) params.set('search', debouncedSvcSearch);

    fetch(`/api/timetable/services?${params.toString()}`)
      .then((r) => r.json())
      .then((d) => {
        if (!active) return;
        setServices(d.services || []);
        setSvcTotal(Number(d.count || 0));
      })
      .finally(() => {
        if (active) setLoading(false);
      });
    return () => {
      active = false;
    };
  }, [
    activeTab,
    svcDay,
    svcClass,
    svcType,
    svcCorridor,
    debouncedSvcSearch,
    svcSort,
    svcPage,
    pageSize,
  ]);

  // Server-side paginated query for Station Schedule Board
  useEffect(() => {
    if (activeTab !== 'station' || !selectedStationId) return;
    let active = true;
    setLoading(true);
    const needStationMeta = stationInfo?.id !== selectedStationId;
    const params = new URLSearchParams({
      day: stationDay,
      page: String(boardPage),
      page_size: String(pageSize || 25),
      include_station: needStationMeta ? 'true' : 'false',
    });
    fetch(`/api/timetable/station/${encodeURIComponent(selectedStationId)}?${params.toString()}`)
      .then((r) => r.json())
      .then((d) => {
        if (!active) return;
        if (d.station) setStationInfo(d.station);
        setStationBoard(d.movements || []);
        setBoardTotal(Number(d.count || 0));
      })
      .finally(() => {
        if (active) setLoading(false);
      });
    return () => {
      active = false;
    };
  }, [activeTab, selectedStationId, stationDay, boardPage, pageSize, stationInfo?.id]);

  // Server-side paginated query for Physical Rakes (legs loaded lazily on expand)
  useEffect(() => {
    if (activeTab !== 'rakes') return;
    let active = true;
    setLoading(true);
    const params = new URLSearchParams({
      page: String(rakePage),
      page_size: String(pageSize || 25),
    });
    if (rakeTypeFilter !== 'all') params.set('rolling_stock_type', rakeTypeFilter);
    if (debouncedRakeSearch) params.set('search', debouncedRakeSearch);
    fetch(`/api/timetable/rakes?${params.toString()}`)
      .then((r) => r.json())
      .then((d) => {
        if (!active) return;
        setRakes(d.rakes || []);
        setRakesTotal(Number(d.count || 0));
      })
      .finally(() => {
        if (active) setLoading(false);
      });
    return () => {
      active = false;
    };
  }, [activeTab, rakeTypeFilter, debouncedRakeSearch, rakePage, pageSize]);

  const toggleRakeExpand = (rakeId) => {
    if (expandedRake === rakeId) {
      setExpandedRake(null);
      return;
    }
    setExpandedRake(rakeId);
    if (rakeServicesCache[rakeId]) return;
    setLoadingRakeId(rakeId);
    fetch(`/api/timetable/rakes/${encodeURIComponent(rakeId)}/services`)
      .then((r) => r.json())
      .then((d) => {
        setRakeServicesCache((prev) => ({ ...prev, [rakeId]: d.services || [] }));
      })
      .catch(() => {})
      .finally(() => {
        setLoadingRakeId((cur) => (cur === rakeId ? null : cur));
      });
  };

  const toggleSort = (key) => {
    setSvcPage(1);
    setSvcSort((prev) =>
      prev.key === key ? { key, dir: prev.dir === 'asc' ? 'desc' : 'asc' } : { key, dir: 'asc' }
    );
  };

  const openServiceDetail = (trainNumber) => {
    fetch(`/api/timetable/services/${encodeURIComponent(trainNumber)}`)
      .then((r) => r.json())
      .then((d) => setSelectedService(d))
      .catch(() => {});
  };

  const filteredStations = useMemo(() => {
    const q = stationSearch.trim().toLowerCase();
    if (!q) return stations;
    return stations.filter(
      (s) => s.name.toLowerCase().includes(q) || s.id.toLowerCase().includes(q)
    );
  }, [stations, stationSearch]);

  const svcTotalPages = pageSize > 0 ? Math.max(1, Math.ceil(svcTotal / pageSize)) : 1;
  const boardTotalPages = Math.max(1, Math.ceil(boardTotal / (pageSize || 25)));
  const rakeTotalPages = Math.max(1, Math.ceil(rakesTotal / (pageSize || 25)));

  return (
    <div className="query-page">
      <div className="query-header">
        <div>
          <h1>Fleet, Timetable & Infrastructure Explorer</h1>
          <p>
            Server-side paginated SQLite queries over 1,060 scheduled services, 149 station
            boards, 122 physical rakes, and 12 rolling stock specs (<code className="mono">trains.db</code>).
          </p>
        </div>

        <div className="query-tabs" role="tablist">
          {TABS.map((t) => (
            <button
              key={t.id}
              type="button"
              role="tab"
              aria-selected={activeTab === t.id}
              className={`tab-btn ${activeTab === t.id ? 'tab-btn-active' : ''}`}
              onClick={() => setActiveTab(t.id)}
            >
              {t.label}
            </button>
          ))}
        </div>
      </div>

      {/* TAB 1: SERVICES */}
      {activeTab === 'services' && (
        <div className="query-panel glass-panel">
          <div className="filter-bar">
            <div className="search-field">
              <Search size={15} />
              <input
                type="text"
                placeholder="Search train #, name, station, rake..."
                value={svcSearch}
                onChange={(e) => {
                  setSvcSearch(e.target.value);
                  setSvcPage(1);
                }}
              />
            </div>

            <select
              value={svcDay}
              onChange={(e) => {
                setSvcDay(e.target.value);
                setSvcPage(1);
              }}
            >
              <option value="mon">Mon–Fri Full Schedule (1,060)</option>
              <option value="sat">Sat–Sun Weekend Schedule (1,032)</option>
            </select>

            <select
              value={svcClass}
              onChange={(e) => {
                setSvcClass(e.target.value);
                setSvcPage(1);
              }}
            >
              <option value="all">All Service Classes</option>
              {serviceClasses.map((c) => (
                <option key={c} value={c}>
                  {c}
                </option>
              ))}
            </select>

            <select
              value={svcType}
              onChange={(e) => {
                setSvcType(e.target.value);
                setSvcPage(1);
              }}
            >
              <option value="all">All Service Types</option>
              <option value="revenue">Revenue</option>
              <option value="ecs_pullout">ECS Pullout</option>
              <option value="ecs_return">ECS Return</option>
              <option value="shunt_to_pocket">Shunt to Pocket</option>
              <option value="shunt_to_platform">Shunt to Platform</option>
            </select>

            <select
              value={svcCorridor}
              onChange={(e) => {
                setSvcCorridor(e.target.value);
                setSvcPage(1);
              }}
            >
              <option value="all">All Corridors</option>
              {corridors.map((c) => (
                <option key={c} value={c}>
                  {c}
                </option>
              ))}
            </select>

            <select
              value={pageSize}
              onChange={(e) => {
                setPageSize(Number(e.target.value));
                setSvcPage(1);
              }}
            >
              <option value={15}>15 / page</option>
              <option value={25}>25 / page</option>
              <option value={50}>50 / page</option>
              <option value={100}>100 / page</option>
            </select>
          </div>

          <div className="table-meta">
            <span>
              Showing <strong>{services.length}</strong> of <strong>{svcTotal}</strong> services
              (page {svcPage}/{svcTotalPages}) {loading ? '• Loading...' : ''}
            </span>
            <span className="hint-text">Click any service row to inspect its stop timeline</span>
          </div>

          <div className="table-wrap">
            <table className="data-table">
              <thead>
                <tr>
                  <th onClick={() => toggleSort('train_number')}>
                    Train <ArrowUpDown size={12} />
                  </th>
                  <th onClick={() => toggleSort('service_class')}>
                    Class <ArrowUpDown size={12} />
                  </th>
                  <th>Type</th>
                  <th onClick={() => toggleSort('origin_station')}>
                    Origin → Destination <ArrowUpDown size={12} />
                  </th>
                  <th onClick={() => toggleSort('departure_sec')}>
                    Departs <ArrowUpDown size={12} />
                  </th>
                  <th>Arrives</th>
                  <th onClick={() => toggleSort('total_distance_km')}>
                    Dist (km) <ArrowUpDown size={12} />
                  </th>
                  <th>Rake</th>
                  <th>Stops</th>
                </tr>
              </thead>
              <tbody>
                {services.map((s) => (
                  <tr
                    key={s.train_number}
                    className="clickable-row"
                    onClick={() => openServiceDetail(s.train_number)}
                  >
                    <td className="mono strong-cell">
                      <div>{s.train_number}</div>
                      <div className="sub-cell">{s.train_name}</div>
                    </td>
                    <td>
                      <span className="badge badge-cyan">{s.service_class}</span>
                    </td>
                    <td>
                      <span className="badge">{s.service_type}</span>
                    </td>
                    <td>
                      <div>
                        {s.origin_station} → {s.dest_station}
                      </div>
                      <div className="sub-cell">{s.corridor || 'Depot / Shunt'}</div>
                    </td>
                    <td className="mono">
                      {s.departure_time}
                      {s.departure_day_offset > 0 ? ` (+${s.departure_day_offset}d)` : ''}
                    </td>
                    <td className="mono">
                      {s.arrival_time}
                      {s.arrival_day_offset > 0 ? ` (+${s.arrival_day_offset}d)` : ''}
                    </td>
                    <td className="mono">{Number(s.total_distance_km).toFixed(1)}</td>
                    <td className="mono">{s.assigned_rake}</td>
                    <td className="mono">{s.stops_count}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>

          <Pagination page={svcPage} totalPages={svcTotalPages} onPage={setSvcPage} />
        </div>
      )}

      {/* TAB 2: STATION BOARD */}
      {activeTab === 'station' && (
        <div className="query-panel glass-panel">
          <div className="filter-bar">
            <div className="search-field">
              <Search size={15} />
              <input
                type="text"
                placeholder="Filter 149 stations..."
                value={stationSearch}
                onChange={(e) => setStationSearch(e.target.value)}
              />
            </div>

            <select
              value={selectedStationId}
              onChange={(e) => {
                setSelectedStationId(e.target.value);
                setBoardPage(1);
              }}
            >
              {filteredStations.map((st) => (
                <option key={st.id} value={st.id}>
                  {st.name} ({st.region_id}) — {st.platforms} plat
                </option>
              ))}
            </select>

            <select
              value={stationDay}
              onChange={(e) => {
                setStationDay(e.target.value);
                setBoardPage(1);
              }}
            >
              <option value="mon">Mon–Fri</option>
              <option value="sat">Sat–Sun</option>
            </select>
          </div>

          {stationInfo && (
            <div className="station-summary-strip">
              <div className="badge badge-cyan">
                <MapPin size={12} /> {stationInfo.name}
              </div>
              <span className="badge">Tier: {stationInfo.tier}</span>
              <span className="badge">Region: {stationInfo.region_id}</span>
              <span className="badge">
                Platforms: {stationInfo.platforms} ({stationInfo.platform_length_m}m)
              </span>
              <span className="badge">Electrification: {stationInfo.electrification}</span>
              {stationInfo.is_terminal && <span className="badge badge-rose">Kopfbahnhof</span>}
              <span className="badge">{boardTotal} movements</span>
            </div>
          )}

          <div className="table-wrap">
            <table className="data-table">
              <thead>
                <tr>
                  <th>Train</th>
                  <th>Class</th>
                  <th>Origin → Dest</th>
                  <th>Track / Edge</th>
                  <th>Arrival</th>
                  <th>Departure</th>
                  <th>Dwell</th>
                  <th>Rake</th>
                </tr>
              </thead>
              <tbody>
                {stationBoard.map((m, idx) => (
                  <tr
                    key={`${m.train_number}-${m.stop_seq}-${idx}`}
                    className="clickable-row"
                    onClick={() => openServiceDetail(m.train_number)}
                  >
                    <td className="mono strong-cell">
                      <div>{m.train_number}</div>
                      <div className="sub-cell">{m.train_name}</div>
                    </td>
                    <td>
                      <span className="badge badge-cyan">{m.service_class}</span>
                    </td>
                    <td>
                      {m.origin_station} → {m.dest_station}
                    </td>
                    <td className="mono sub-cell">{m.edge_id}</td>
                    <td className="mono">
                      {m.arrival_time}
                      {m.arrival_day_offset > 0 ? ` (+${m.arrival_day_offset}d)` : ''}
                    </td>
                    <td className="mono">
                      {m.departure_time}
                      {m.departure_day_offset > 0 ? ` (+${m.departure_day_offset}d)` : ''}
                    </td>
                    <td className="mono">{Math.round(m.dwell_sec)}s</td>
                    <td className="mono">{m.assigned_rake}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>

          <Pagination page={boardPage} totalPages={boardTotalPages} onPage={setBoardPage} />
        </div>
      )}

      {/* TAB 3: RAKES */}
      {activeTab === 'rakes' && (
        <div className="query-panel glass-panel">
          <div className="filter-bar">
            <div className="search-field">
              <Search size={15} />
              <input
                type="text"
                placeholder="Search rake ID, home depot, stabling edge..."
                value={rakeSearch}
                onChange={(e) => {
                  setRakeSearch(e.target.value);
                  setRakePage(1);
                }}
              />
            </div>

            <select
              value={rakeTypeFilter}
              onChange={(e) => {
                setRakeTypeFilter(e.target.value);
                setRakePage(1);
              }}
            >
              <option value="all">All Rolling Stock Types</option>
              {rollingStock.map((rs) => (
                <option key={rs.type_id} value={rs.type_id}>
                  {rs.name} ({rs.type_id})
                </option>
              ))}
            </select>
          </div>

          <div className="table-meta">
            <span>
              Showing <strong>{rakes.length}</strong> of <strong>{rakesTotal}</strong> rakes (page{' '}
              {rakePage}/{rakeTotalPages})
            </span>
            <span className="hint-text">Click a rake row to expand its chained service legs</span>
          </div>

          <div className="table-wrap">
            <table className="data-table">
              <thead>
                <tr>
                  <th>Rake ID</th>
                  <th>Consist</th>
                  <th>Class</th>
                  <th>Home Depot</th>
                  <th>Stabling Edge</th>
                  <th>Cycle Days</th>
                  <th>Assigned Legs</th>
                </tr>
              </thead>
              <tbody>
                {rakes.map((rk) => (
                  <React.Fragment key={rk.rake_id}>
                    <tr
                      className="clickable-row"
                      onClick={() => toggleRakeExpand(rk.rake_id)}
                    >
                      <td className="mono strong-cell">{rk.rake_id}</td>
                      <td>{rk.rolling_stock_name || rk.rolling_stock_type}</td>
                      <td>
                        <span className="badge badge-cyan">{rk.service_class}</span>
                      </td>
                      <td>{rk.home_depot}</td>
                      <td className="mono sub-cell">{rk.stabling_edge_id}</td>
                      <td className="mono">{rk.cycle_days}d</td>
                      <td className="mono">{rk.assigned_services_count}</td>
                    </tr>
                    {expandedRake === rk.rake_id && (
                      <tr className="expanded-row">
                        <td colSpan={7}>
                          {loadingRakeId === rk.rake_id && !rakeServicesCache[rk.rake_id] ? (
                            <span className="sub-cell">Loading chained service legs...</span>
                          ) : (
                            <div className="rake-chain">
                              {(rakeServicesCache[rk.rake_id] || []).map((leg) => (
                                <button
                                  key={leg.train_number}
                                  type="button"
                                  className="rake-leg-chip"
                                  onClick={() => openServiceDetail(leg.train_number)}
                                >
                                  <span className="mono">{leg.train_number}</span>
                                  <span>
                                    {leg.origin_station}→{leg.dest_station}
                                  </span>
                                  <span className="sub-cell">{leg.departure_time}</span>
                                </button>
                              ))}
                            </div>
                          )}
                        </td>
                      </tr>
                    )}
                  </React.Fragment>
                ))}
              </tbody>
            </table>
          </div>

          <Pagination page={rakePage} totalPages={rakeTotalPages} onPage={setRakePage} />
        </div>
      )}

      {/* TAB 4: ROLLING STOCK */}
      {activeTab === 'rolling-stock' && (
        <div className="rs-grid">
          {rollingStock.map((rs) => (
            <div key={rs.type_id} className="rs-card glass-panel">
              <div className="rs-card-head">
                <div>
                  <h3>{rs.name}</h3>
                  <div className="mono sub-cell">{rs.type_id}</div>
                </div>
                <span className="badge badge-cyan">{rs.service_class}</span>
              </div>
              <div className="rs-metrics">
                <div>
                  <span>Max Speed</span>
                  <strong className="mono">{rs.max_speed_kmh} km/h</strong>
                </div>
                <div>
                  <span>Power / TE</span>
                  <strong className="mono">
                    {Math.round(rs.max_power_kw)} kW / {rs.max_tractive_effort_kn} kN
                  </strong>
                </div>
                <div>
                  <span>Length / Mass</span>
                  <strong className="mono">
                    {rs.total_length_m} m / {rs.gross_weight_tons} t
                  </strong>
                </div>
                <div>
                  <span>Power Supply</span>
                  <strong className="mono">{rs.supported_voltages.join(', ')}</strong>
                </div>
                <div>
                  <span>Priority / Cars</span>
                  <strong className="mono">
                    P{rs.priority} • {rs.carriages_count} cars
                  </strong>
                </div>
                <div>
                  <span>Turnaround / Rev</span>
                  <strong className="mono">
                    {Math.round(rs.min_turnaround_sec)}s / {Math.round(rs.cab_reversal_sec)}s
                  </strong>
                </div>
              </div>
            </div>
          ))}
        </div>
      )}

      {/* SERVICE DETAIL MODAL */}
      {selectedService && (
        <div className="modal-backdrop" onClick={() => setSelectedService(null)}>
          <div className="modal-card glass-panel" onClick={(e) => e.stopPropagation()}>
            <div className="modal-header">
              <div>
                <div className="badge badge-cyan">{selectedService.service_class}</div>
                <h2>
                  {selectedService.train_number} — {selectedService.train_name}
                </h2>
                <p className="sub-cell">
                  Rake <span className="mono">{selectedService.assigned_rake}</span> •{' '}
                  {selectedService.total_distance_km} km • {selectedService.route_edges_count} edges
                </p>
              </div>
              <button
                type="button"
                className="btn"
                onClick={() => setSelectedService(null)}
                aria-label="Close service details"
              >
                <X size={16} />
              </button>
            </div>

            <div className="table-wrap modal-stops-wrap">
              <table className="data-table">
                <thead>
                  <tr>
                    <th>#</th>
                    <th>Station</th>
                    <th>Platform / Edge</th>
                    <th>Arrival</th>
                    <th>Departure</th>
                    <th>Dwell</th>
                  </tr>
                </thead>
                <tbody>
                  {(selectedService.stops || []).map((st) => (
                    <tr key={st.stop_seq}>
                      <td className="mono">{st.stop_seq}</td>
                      <td>
                        <strong>{st.station_id}</strong>
                      </td>
                      <td className="mono sub-cell">{st.edge_id}</td>
                      <td className="mono">{st.arrival_time}</td>
                      <td className="mono">{st.departure_time}</td>
                      <td className="mono">{Math.round(st.dwell_sec)}s</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </div>
        </div>
      )}

      <Footer />
    </div>
  );
}

function Pagination({ page, totalPages, onPage }) {
  if (totalPages <= 1) return null;
  return (
    <div className="pagination-bar">
      <button
        type="button"
        className="btn"
        disabled={page <= 1}
        onClick={() => onPage(page - 1)}
      >
        <ChevronLeft size={14} /> Prev
      </button>
      <span className="mono">
        Page {page} / {totalPages}
      </span>
      <button
        type="button"
        className="btn"
        disabled={page >= totalPages}
        onClick={() => onPage(page + 1)}
      >
        Next <ChevronRight size={14} />
      </button>
    </div>
  );
}
