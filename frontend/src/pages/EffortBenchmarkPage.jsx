import React, { useState, useEffect, useRef, useMemo } from 'react';
import {
  Upload,
  FileSpreadsheet,
  Search,
  AlertCircle,
  X,
  CheckCircle2,
  Trash2,
  Sparkles,
  BadgeCheck,
  Table2,
} from 'lucide-react';
import { apiService } from '../services/apiService';
import { formatErrorMessage } from '../utils/notificationUtils';

const CLUSTER_COLORS = ['#6F2DBD', '#0D9488', '#2563EB', '#D97706', '#A663CC', '#635B70'];

function hashStr(str) {
  let h = 2166136261;
  for (let i = 0; i < str.length; i++) {
    h ^= str.charCodeAt(i);
    h = Math.imul(h, 16777619);
  }
  return Math.abs(h);
}

function seededRand(seed) {
  const s = (seed * 16807) % 2147483647;
  return (s - 1) / 2147483646;
}

function getConfidenceStyle(conf) {
  const c = (conf || '').toUpperCase();
  if (c === 'HIGH') {
    return { label: 'High', cls: 'bg-rn-success-bg text-rn-success-text border-rn-success-border' };
  }
  if (c === 'MEDIUM') {
    return { label: 'Medium', cls: 'bg-rn-warning-bg text-rn-warning-text border-rn-warning-border' };
  }
  return { label: conf || 'Low', cls: 'bg-rn-surface-muted text-rn-ink-secondary border-rn-border' };
}

export function EffortBenchmarkPage() {
  const fileInputRef = useRef(null);
  const [datasets, setDatasets] = useState([]);
  const [activeDatasetId, setActiveDatasetId] = useState('');
  const [overview, setOverview] = useState(null);
  const [agentBenchmark, setAgentBenchmark] = useState(null);
  const [loading, setLoading] = useState(false);
  const [uploading, setUploading] = useState(false);
  const [errorMessage, setErrorMessage] = useState(null);
  const [isDragging, setIsDragging] = useState(false);

  const [filters, setFilters] = useState({
    cluster: 'ALL',
    capability_category: 'ALL',
    tier: 'ALL',
    priority: 'ALL',
    outcome: 'ALL',
    search: '',
  });

  const [drilldownTicket, setDrilldownTicket] = useState(null);
  const [drilldownLoading, setDrilldownLoading] = useState(false);
  const [hoverNode, setHoverNode] = useState(null);

  useEffect(() => {
    loadInitialData();
  }, []);

  const loadInitialData = async () => {
    setLoading(true);
    try {
      const [list, agentData] = await Promise.all([
        apiService.listEffortDatasets(),
        apiService.getActualAgentBenchmark(),
      ]);
      setDatasets(list || []);
      setAgentBenchmark(agentData || null);

      if (list && list.length > 0) {
        const firstId = list[0].dataset_id;
        setActiveDatasetId(firstId);
        const ov = await apiService.getEffortOverviewV2(firstId);
        setOverview(ov);
      }
    } catch (err) {
      console.warn('Failed to load Effort Benchmark:', err);
    } finally {
      setLoading(false);
    }
  };

  const refreshOverview = async (dsId, nextFilters = filters) => {
    if (!dsId) return;
    setLoading(true);
    setErrorMessage(null);
    try {
      const ov = await apiService.getEffortOverviewV2(dsId, nextFilters);
      setOverview(ov);
    } catch (err) {
      setErrorMessage(formatErrorMessage(err, 'Failed to load benchmark overview'));
    } finally {
      setLoading(false);
    }
  };

  const handleSelectDataset = async (dsId) => {
    setActiveDatasetId(dsId);
    const reset = {
      cluster: 'ALL',
      capability_category: 'ALL',
      tier: 'ALL',
      priority: 'ALL',
      outcome: 'ALL',
      search: '',
    };
    setFilters(reset);
    await refreshOverview(dsId, reset);
  };

  const handleFilterChange = async (key, val) => {
    const updated = { ...filters, [key]: val };
    setFilters(updated);
    if (activeDatasetId) {
      await refreshOverview(activeDatasetId, updated);
    }
  };

  const handleFileUpload = async (file) => {
    if (!file) return;
    setUploading(true);
    setErrorMessage(null);
    try {
      const result = await apiService.uploadHistoricalTicketsSheet(file);
      const list = await apiService.listEffortDatasets();
      setDatasets(list || []);
      setActiveDatasetId(result.dataset_id);
      if (result.overview_v2) {
        setOverview(result.overview_v2);
      } else {
        await refreshOverview(result.dataset_id);
      }
    } catch (err) {
      setErrorMessage(formatErrorMessage(err, 'Failed to upload and analyze spreadsheet'));
    } finally {
      setUploading(false);
      if (fileInputRef.current) fileInputRef.current.value = '';
    }
  };

  const handleDeleteDataset = async () => {
    if (!activeDatasetId) return;
    if (!window.confirm('Delete this uploaded benchmark dataset?')) return;
    try {
      await apiService.deleteEffortDataset(activeDatasetId);
      const list = await apiService.listEffortDatasets();
      setDatasets(list || []);
      if (list && list.length > 0) {
        await handleSelectDataset(list[0].dataset_id);
      } else {
        setActiveDatasetId('');
        setOverview(null);
      }
    } catch (err) {
      setErrorMessage(formatErrorMessage(err, 'Failed to delete dataset'));
    }
  };

  const openTicketDrilldown = async (ticketId) => {
    if (!activeDatasetId || !ticketId) return;
    setDrilldownLoading(true);
    try {
      const detail = await apiService.getEffortTicketDrilldown(activeDatasetId, ticketId);
      setDrilldownTicket(detail);
    } catch (err) {
      setErrorMessage(formatErrorMessage(err, `Failed to load details for ${ticketId}`));
    } finally {
      setDrilldownLoading(false);
    }
  };

  const formatDuration = (hours, minutes) => {
    if (hours === null || hours === undefined) return 'Unavailable';
    if (hours >= 24) return `${(hours / 24).toFixed(1)}d (${hours}h)`;
    if (hours >= 1) return `${hours}h (${minutes}m)`;
    return `${minutes}m`;
  };

  const actualPerf = overview?.actual_ai_performance;
  const effortComp = overview?.human_vs_ai_comparison;
  const predAnalytics = overview?.predictive_analytics;
  const filterOpts = overview?.filter_options || { clusters: [], priorities: [], tiers: [] };

  // Derive 5 KPI values from overview + provenance metrics
  const kpiCards = useMemo(() => {
    const pMetrics = effortComp?.provenance_metrics || [];
    const findMetric = (keywords) =>
      pMetrics.find((m) => keywords.some((kw) => (m.metric || '').toLowerCase().includes(kw)));

    const humanMetric = findMetric(['human']);
    const agentMetric = findMetric(['agent', 'ai execution']);
    const savedMetric = findMetric(['saved', 'displaced']);

    const ticketsAnalyzed =
      overview?.filtered_tickets_count ?? overview?.total_tickets_in_dataset ?? 0;
    const measuredRuns =
      actualPerf?.kpis?.executed_count ?? agentBenchmark?.total_runs ?? 0;

    return [
      {
        label: 'Tickets analyzed',
        tag: 'ACTUAL',
        value: String(ticketsAnalyzed),
        note: 'From uploaded dataset',
      },
      {
        label: 'Human active effort',
        tag: humanMetric?.source === 'ACTUAL_TELEMETRY' ? 'ACTUAL' : 'ESTIMATED',
        value: humanMetric?.value || '—',
        note: humanMetric?.note || 'Median predicted hands-on',
      },
      {
        label: 'Agent execution',
        tag: agentMetric?.source === 'ACTUAL_TELEMETRY' ? 'ACTUAL' : 'ESTIMATED',
        value: agentMetric?.value || (actualPerf?.kpis?.avg_agent_execution_seconds != null ? `${actualPerf.kpis.avg_agent_execution_seconds}s` : '—'),
        note: agentMetric?.note || 'Median solution guide',
      },
      {
        label: 'Potential saved',
        tag: 'ESTIMATED',
        value: savedMetric?.value || '—',
        note: savedMetric?.note || `Projected across ${ticketsAnalyzed} tickets`,
      },
      {
        label: 'Measured runs',
        tag: 'ACTUAL',
        value: String(measuredRuns),
        note: measuredRuns > 0 ? 'Verified execution telemetry' : 'No timed telemetry yet',
      },
    ];
  }, [overview, effortComp, actualPerf, agentBenchmark]);

  // Build semantic cluster graph from overview.tickets_preview
  const clusterGraph = useMemo(() => {
    const tickets = overview?.tickets_preview || [];
    if (tickets.length === 0) return { clusters: [], nodes: [], edges: [] };

    const clusterMap = new Map();
    tickets.forEach((t) => {
      const cName = t.capability_assessment?.cluster_name || 'General Operations';
      if (!clusterMap.has(cName)) {
        clusterMap.set(cName, []);
      }
      clusterMap.get(cName).push(t);
    });

    const clusterNames = Array.from(clusterMap.keys());
    const centers = [
      { cx: 290, cy: 210, rx: 155, ry: 56 },
      { cx: 660, cy: 100, rx: 175, ry: 56 },
      { cx: 650, cy: 220, rx: 170, ry: 52 },
      { cx: 300, cy: 100, rx: 155, ry: 52 },
      { cx: 480, cy: 160, rx: 140, ry: 55 },
    ];

    const clusters = clusterNames.map((name, idx) => {
      const c = centers[idx % centers.length];
      return {
        name,
        color: CLUSTER_COLORS[idx % CLUSTER_COLORS.length],
        ...c,
      };
    });

    const nodes = [];
    const edges = [];

    clusters.forEach((cl) => {
      const items = clusterMap.get(cl.name) || [];
      const clusterNodes = items.map((t, idx) => {
        const h = hashStr(t.ticket_id || String(idx));
        const r1 = seededRand((h % 10000) + 17) - 0.5;
        const r2 = seededRand(((h >> 4) % 10000) + 31) - 0.5;
        const x = Math.max(56, Math.min(904, cl.cx + r1 * cl.rx * 1.7));
        const y = Math.max(28, Math.min(292, cl.cy + r2 * cl.ry * 1.7));
        return {
          id: t.ticket_id,
          title: t.title || t.summary || '',
          cluster: cl.name,
          color: cl.color,
          x,
          y,
          featured: idx < 2,
        };
      });

      clusterNodes.forEach((n, idx) => {
        const neighbors = clusterNodes
          .map((m, j) => ({ m, j, d: Math.hypot(n.x - m.x, n.y - m.y) }))
          .filter((o) => o.j !== idx && o.d < 160)
          .sort((a, b) => a.d - b.d)
          .slice(0, 2);

        neighbors.forEach(({ m }) => {
          if (n.id < m.id) {
            edges.push({ x1: n.x, y1: n.y, x2: m.x, y2: m.y, color: cl.color });
          }
        });
      });

      nodes.push(...clusterNodes);
    });

    return { clusters, nodes, edges };
  }, [overview]);

  // Cohort grouped bar chart data
  const cohortChartData = useMemo(() => {
    const cohorts = effortComp?.cohort_comparisons || [];
    if (cohorts.length === 0) return { items: [], maxVal: 120 };

    const items = cohorts.slice(0, 5).map((c) => {
      const humanMin =
        c.human_active_effort_avg_minutes != null
          ? Number(c.human_active_effort_avg_minutes)
          : c.predicted_human_effort_avg_minutes != null
          ? Number(c.predicted_human_effort_avg_minutes)
          : 0;

      const agentMin =
        c.predicted_agent_avg_minutes != null
          ? Number(c.predicted_agent_avg_minutes)
          : c.actual_agent_avg_seconds != null
          ? Number((c.actual_agent_avg_seconds / 60).toFixed(1))
          : 0;

      return {
        name: c.cluster_name,
        count: c.ticket_count,
        humanMin,
        agentMin,
      };
    });

    const rawMax = Math.max(10, ...items.map((i) => Math.max(i.humanMin, i.agentMin)));
    const maxVal = Math.ceil(rawMax / 20) * 20;
    return { items, maxVal };
  }, [effortComp]);

  // Projected comparison rows
  const comparisonRows = useMemo(() => {
    const projected = predAnalytics?.projected_comparisons || [];
    if (projected.length > 0) {
      const clusterByTicket = new Map();
      (overview?.tickets_preview || []).forEach((t) => {
        clusterByTicket.set(t.ticket_id, t.capability_assessment?.cluster_name || 'General');
      });
      return projected.map((pr) => ({
        ticket_id: pr.ticket_id,
        category: clusterByTicket.get(pr.ticket_id) || 'Operations',
        humanEffort: `${pr.human_effort_minutes} min (est.)`,
        agentEffort: `${pr.predicted_agent_minutes} min (est.)`,
        diff: `~${pr.projected_difference_minutes} min`,
        confidence: pr.agent_confidence || pr.human_confidence || 'MEDIUM',
      }));
    }
    return [];
  }, [predAnalytics, overview]);

  return (
    <div className="w-full max-w-[1440px] mx-auto space-y-6 pb-12 font-poppins">
      {/* Header */}
      <div className="flex flex-wrap items-center justify-between gap-4">
        <div>
          <h1 className="font-headline text-[24px] leading-[32px] font-semibold tracking-[-0.3px] text-rn-ink">
            Effort Benchmark
          </h1>
          <p className="text-[13px] leading-[18px] text-rn-ink-secondary mt-0.5">
            Separates verified AI execution telemetry from model-predicted human and agent effort.
          </p>
        </div>

        <div className="flex items-center gap-2.5">
          <input
            ref={fileInputRef}
            type="file"
            accept=".xlsx,.xls,.csv,.tsv"
            className="hidden"
            onChange={(e) => handleFileUpload(e.target.files?.[0])}
          />
          <button
            type="button"
            onClick={() => fileInputRef.current?.click()}
            disabled={uploading}
            className="inline-flex items-center gap-1.5 px-4 py-2 rounded-[8px] bg-rn-primary hover:bg-rn-primary-hover text-white text-[13px] font-medium transition-colors cursor-pointer disabled:opacity-50"
          >
            <Upload className={`w-4 h-4 ${uploading ? 'animate-bounce' : ''}`} />
            <span>{uploading ? 'Evaluating Dataset...' : 'Upload Excel / CSV'}</span>
          </button>
          {activeDatasetId && (
            <button
              type="button"
              onClick={handleDeleteDataset}
              title="Delete active dataset"
              aria-label="Delete active dataset"
              className="p-2 rounded-[8px] border border-rn-border bg-rn-surface text-rn-ink-secondary hover:text-rn-danger-text hover:bg-rn-danger-bg hover:border-rn-danger-border transition-colors cursor-pointer"
            >
              <Trash2 className="w-4 h-4" />
            </button>
          )}
        </div>
      </div>

      {/* Error Banner */}
      {errorMessage && (
        <div className="p-3.5 rounded-[10px] bg-rn-danger-bg border border-rn-danger-border text-rn-danger-text text-[13px] flex items-center justify-between gap-3">
          <div className="flex items-center gap-2">
            <AlertCircle className="w-4 h-4 shrink-0" />
            <span>{errorMessage}</span>
          </div>
          <button
            type="button"
            onClick={() => setErrorMessage(null)}
            className="p-1 rounded hover:bg-white/60 cursor-pointer"
          >
            <X className="w-4 h-4" />
          </button>
        </div>
      )}

      {/* Upload Area & Dataset Selector */}
      <div
        onDragOver={(e) => {
          e.preventDefault();
          setIsDragging(true);
        }}
        onDragLeave={() => setIsDragging(false)}
        onDrop={(e) => {
          e.preventDefault();
          setIsDragging(false);
          const dropped = e.dataTransfer.files?.[0];
          if (dropped) handleFileUpload(dropped);
        }}
        onClick={() => !activeDatasetId && fileInputRef.current?.click()}
        className={`bg-rn-surface rounded-[12px] shadow-sm transition-all ${
          activeDatasetId
            ? 'p-4 border border-rn-border'
            : 'p-10 border-2 border-dashed border-rn-border-strong hover:border-rn-primary cursor-pointer'
        } ${isDragging ? 'border-rn-primary bg-rn-primary-container/40' : ''}`}
      >
        <div className="flex flex-wrap items-center justify-between gap-4">
          <div className="flex items-center gap-3.5">
            <div className="w-10 h-10 rounded-[8px] bg-rn-primary-container text-rn-primary border border-rn-primary-border flex items-center justify-center shrink-0">
              {overview ? <Table2 className="w-5 h-5" /> : <FileSpreadsheet className="w-5 h-5" />}
            </div>
            <div>
              {overview ? (
                <>
                  <div className="flex items-center gap-2 flex-wrap">
                    <p className="text-[14px] font-semibold text-rn-ink">{overview.filename}</p>
                    <span className="inline-flex items-center gap-1 px-2 py-0.5 rounded-[6px] bg-rn-success-bg text-rn-success-text border border-rn-success-border text-[11px] font-medium">
                      <CheckCircle2 className="w-3 h-3" />
                      <span>{overview.analysis_status || 'Loaded'}</span>
                    </span>
                  </div>
                  <p className="text-[12px] text-rn-ink-secondary tabular-nums mt-0.5">
                    {overview.filtered_tickets_count} of {overview.total_tickets_in_dataset} tickets shown
                    {Object.keys(overview.detected_columns || {}).length > 0 &&
                      ` · Mapped: ${Object.keys(overview.detected_columns).join(', ')}`}
                  </p>
                </>
              ) : (
                <>
                  <p className="text-[14px] font-semibold text-rn-ink">
                    Drop a historical tickets Excel (.xlsx, .xls) or CSV file here to launch Effort Benchmark
                  </p>
                  <p className="text-[12px] text-rn-ink-secondary mt-0.5">
                    Supports duplicate-safe ingestion, capability scoring (C1–C4), and provenance-tagged effort comparisons.
                  </p>
                </>
              )}
            </div>
          </div>

          {datasets.length > 0 && (
            <div className="flex items-center gap-2 shrink-0">
              <label htmlFor="dataset-select" className="text-[12px] font-medium text-rn-ink-secondary">
                Dataset
              </label>
              <select
                id="dataset-select"
                value={activeDatasetId}
                onChange={(e) => handleSelectDataset(e.target.value)}
                className="px-3 py-1.5 rounded-[8px] bg-rn-surface border border-rn-border text-[13px] text-rn-ink focus:border-rn-primary focus:outline-none cursor-pointer"
              >
                {datasets.map((d) => (
                  <option key={d.dataset_id} value={d.dataset_id}>
                    {d.filename} ({d.analyzed_count} rows)
                  </option>
                ))}
              </select>
            </div>
          )}
        </div>
      </div>

      {/* Filters */}
      {overview && (
        <div className="bg-rn-surface border border-rn-border rounded-[12px] p-3.5 shadow-sm flex flex-wrap items-center gap-2.5">
          <div className="relative flex-1 min-w-[200px]">
            <Search className="w-4 h-4 absolute left-3 top-1/2 -translate-y-1/2 text-rn-ink-secondary pointer-events-none" />
            <input
              type="search"
              aria-label="Search ticket ID or title"
              placeholder="Search ticket ID or title..."
              value={filters.search}
              onChange={(e) => handleFilterChange('search', e.target.value)}
              className="w-full pl-9 pr-3 py-2 rounded-[8px] bg-rn-surface-muted border border-rn-border text-[13px] text-rn-ink placeholder:text-rn-ink-secondary focus:bg-rn-surface focus:border-rn-primary focus:outline-none"
            />
          </div>

          <select
            aria-label="Category filter"
            value={filters.cluster}
            onChange={(e) => handleFilterChange('cluster', e.target.value)}
            className="px-3 py-2 rounded-[8px] bg-rn-surface border border-rn-border text-[13px] text-rn-ink focus:border-rn-primary focus:outline-none cursor-pointer"
          >
            <option value="ALL">All Categories</option>
            {filterOpts.clusters.map((c) => (
              <option key={c} value={c}>
                {c}
              </option>
            ))}
          </select>

          <select
            aria-label="Capability filter"
            value={filters.capability_category}
            onChange={(e) => handleFilterChange('capability_category', e.target.value)}
            className="px-3 py-2 rounded-[8px] bg-rn-surface border border-rn-border text-[13px] text-rn-ink focus:border-rn-primary focus:outline-none cursor-pointer"
          >
            <option value="ALL">All Capabilities (C1–C4)</option>
            <option value="FULLY_AUTOMATABLE">C1: Fully Automatable</option>
            <option value="AI_ASSISTED">C2: AI-Assisted</option>
            <option value="HUMAN_DEPENDENT">C3: Human-Dependent</option>
            <option value="UNKNOWN">C4: Unknown</option>
          </select>

          <select
            aria-label="Priority filter"
            value={filters.priority}
            onChange={(e) => handleFilterChange('priority', e.target.value)}
            className="px-3 py-2 rounded-[8px] bg-rn-surface border border-rn-border text-[13px] text-rn-ink focus:border-rn-primary focus:outline-none cursor-pointer"
          >
            <option value="ALL">All Priorities</option>
            {filterOpts.priorities.map((p) => (
              <option key={p} value={p}>
                {p}
              </option>
            ))}
          </select>

          {loading && <span className="text-[12px] text-rn-primary font-medium ml-auto">Updating...</span>}
        </div>
      )}

      {/* 5 KPI Cards tagged ACTUAL / ESTIMATED */}
      {overview && (
        <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-5 gap-4">
          {kpiCards.map((card) => {
            const isActual = card.tag === 'ACTUAL';
            return (
              <div
                key={card.label}
                className="bg-rn-surface border border-rn-border rounded-[12px] p-4 shadow-sm flex flex-col gap-2"
              >
                <div className="flex items-center justify-between gap-1.5">
                  <span className="text-[12px] font-medium text-rn-ink-secondary">{card.label}</span>
                  <span
                    className={`inline-flex items-center gap-1 px-2 py-0.5 rounded-[6px] border text-[11px] font-medium shrink-0 ${
                      isActual
                        ? 'bg-rn-info-bg text-rn-info-text border-rn-info-border'
                        : 'bg-rn-primary-container text-rn-primary border-rn-primary-border'
                    }`}
                  >
                    {isActual ? <BadgeCheck className="w-3 h-3" /> : <Sparkles className="w-3 h-3" />}
                    <span>{card.tag}</span>
                  </span>
                </div>
                <p className="text-[26px] leading-[32px] font-semibold tracking-[-0.5px] text-rn-ink tabular-nums">
                  {card.value}
                </p>
                <p className="text-[12px] text-rn-ink-secondary truncate" title={card.note}>
                  {card.note}
                </p>
              </div>
            );
          })}
        </div>
      )}

      {/* Tickets Clustering: Semantic Knowledge Graph */}
      {overview && clusterGraph.nodes.length > 0 && (
        <div className="bg-rn-surface border border-rn-border rounded-[12px] p-5 shadow-sm space-y-4">
          <div className="flex flex-wrap items-center justify-between gap-3">
            <div>
              <h2 className="text-[15px] font-semibold text-rn-ink">Tickets Clustering</h2>
              <p className="text-[12px] text-rn-ink-secondary">
                Semantic similarity network of referenced tickets across category clusters
              </p>
            </div>
            <div className="flex flex-wrap items-center gap-4">
              {clusterGraph.clusters.map((cl) => (
                <span
                  key={cl.name}
                  className="inline-flex items-center gap-1.5 text-[12px] font-medium text-rn-ink"
                >
                  <span
                    className="w-2.5 h-2.5 rounded-full inline-block"
                    style={{ backgroundColor: cl.color }}
                  />
                  <span>{cl.name}</span>
                </span>
              ))}
            </div>
          </div>

          <div className="relative w-full">
            <svg
              viewBox="0 0 960 320"
              className="w-full h-[320px] rounded-[8px] bg-rn-bg border border-rn-border"
              role="img"
              aria-label="Semantic knowledge graph of referenced tickets across category clusters"
            >
              {/* Cluster halos */}
              {clusterGraph.clusters.map((cl) => (
                <ellipse
                  key={cl.name}
                  cx={cl.cx}
                  cy={cl.cy}
                  rx={cl.rx + 26}
                  ry={cl.ry + 20}
                  fill={cl.color}
                  fillOpacity="0.05"
                />
              ))}

              {/* Edges */}
              {clusterGraph.edges.map((e, i) => (
                <line
                  key={i}
                  x1={e.x1}
                  y1={e.y1}
                  x2={e.x2}
                  y2={e.y2}
                  stroke={e.color}
                  strokeWidth="1"
                  strokeOpacity="0.24"
                />
              ))}

              {/* Nodes */}
              {clusterGraph.nodes.map((n) => (
                <g
                  key={n.id}
                  className="cursor-pointer"
                  onMouseEnter={() => setHoverNode(n)}
                  onMouseLeave={() => setHoverNode(null)}
                  onClick={() => openTicketDrilldown(n.id)}
                >
                  <circle
                    cx={n.x}
                    cy={n.y}
                    r={n.featured ? 7 : 5.2}
                    fill={n.color}
                    fillOpacity={n.featured ? 0.95 : 0.6}
                    stroke={n.featured ? '#FFFFFF' : n.color}
                    strokeWidth={n.featured ? 2.2 : 1}
                  />
                  {n.featured && (
                    <g>
                      <rect
                        x={n.x + 10}
                        y={n.y - 10}
                        width={n.id.length * 7.2 + 12}
                        height={20}
                        rx={4}
                        fill="#FFFFFF"
                        stroke="#CEC3D5"
                      />
                      <text
                        x={n.x + 16}
                        y={n.y + 4}
                        fill="#171123"
                        fontSize="11"
                        fontWeight="600"
                        fontFamily="Source Code Pro, monospace"
                      >
                        {n.id}
                      </text>
                    </g>
                  )}
                </g>
              ))}
            </svg>

            {hoverNode && (
              <div
                className="absolute z-10 pointer-events-none bg-rn-surface border border-rn-border rounded-[8px] px-3 py-2 shadow-sm max-w-[280px]"
                style={{
                  left: `${Math.min(72, Math.max(4, (hoverNode.x / 960) * 100))}%`,
                  top: `${Math.max(4, (hoverNode.y / 320) * 100 - 16)}%`,
                }}
              >
                <div className="flex items-center gap-1.5">
                  <span
                    className="w-2 h-2 rounded-full shrink-0"
                    style={{ backgroundColor: hoverNode.color }}
                  />
                  <span className="font-sourcecode text-[12px] font-semibold text-rn-primary">
                    {hoverNode.id}
                  </span>
                  <span className="text-[11px] font-medium text-rn-ink truncate">
                    {hoverNode.cluster}
                  </span>
                </div>
                {hoverNode.title && (
                  <p className="text-[12px] text-rn-ink-secondary mt-0.5 line-clamp-2">
                    {hoverNode.title}
                  </p>
                )}
              </div>
            )}
          </div>
        </div>
      )}

      {/* Estimated Effort by Cluster Cohort (Grouped Bar Chart) */}
      {overview && cohortChartData.items.length > 0 && (
        <div className="bg-rn-surface border border-rn-border rounded-[12px] p-5 shadow-sm space-y-4">
          <div className="flex flex-wrap items-center justify-between gap-3">
            <div>
              <h2 className="text-[15px] font-semibold text-rn-ink">
                Estimated Effort by Cluster Cohort
              </h2>
              <p className="text-[12px] text-rn-ink-secondary">
                Mean active minutes per ticket (human predicted vs. agent solution guide)
              </p>
            </div>
            <div className="flex items-center gap-4">
              <span className="inline-flex items-center gap-1.5 text-[12px] font-medium text-rn-ink">
                <span className="w-3 h-3 rounded-[3px] bg-rn-ink-secondary inline-block" />
                Human effort (min)
              </span>
              <span className="inline-flex items-center gap-1.5 text-[12px] font-medium text-rn-ink">
                <span className="w-3 h-3 rounded-[3px] bg-rn-primary inline-block" />
                Estimated agent (min)
              </span>
            </div>
          </div>

          <div className="w-full overflow-x-auto">
            <svg
              viewBox="0 0 760 220"
              className="w-full h-[220px]"
              role="img"
              aria-label="Grouped bar chart comparing human effort and estimated agent time across cohorts"
            >
              {[0, 0.33, 0.66, 1].map((frac, idx) => {
                const y = 155 - frac * 135;
                const val = Math.round(frac * cohortChartData.maxVal);
                return (
                  <g key={idx}>
                    <line
                      x1="60"
                      y1={y}
                      x2="730"
                      y2={y}
                      stroke="#E5E0EC"
                      strokeDasharray={idx === 0 ? undefined : '3 3'}
                    />
                    <text
                      x="50"
                      y={y + 4}
                      textAnchor="end"
                      fill="#635B70"
                      fontSize="11"
                      fontFamily="Poppins, sans-serif"
                    >
                      {val}m
                    </text>
                  </g>
                );
              })}

              {cohortChartData.items.map((item, idx) => {
                const slotW = 660 / cohortChartData.items.length;
                const centerX = 70 + idx * slotW + slotW / 2;
                const hHeight = Math.max(4, (item.humanMin / cohortChartData.maxVal) * 135);
                const aHeight = Math.max(3, (item.agentMin / cohortChartData.maxVal) * 135);
                const shortName =
                  item.name.length > 24 ? `${item.name.slice(0, 22)}...` : item.name;

                return (
                  <g key={item.name}>
                    <rect
                      x={centerX - 42}
                      y={155 - hHeight}
                      width="38"
                      height={hHeight}
                      rx="4"
                      fill="#635B70"
                    />
                    <text
                      x={centerX - 23}
                      y={155 - hHeight - 6}
                      textAnchor="middle"
                      fill="#171123"
                      fontSize="11"
                      fontFamily="Poppins, sans-serif"
                    >
                      {item.humanMin}m
                    </text>

                    <rect
                      x={centerX + 4}
                      y={155 - aHeight}
                      width="38"
                      height={aHeight}
                      rx="4"
                      fill="#6F2DBD"
                    />
                    <text
                      x={centerX + 23}
                      y={155 - aHeight - 6}
                      textAnchor="middle"
                      fill="#6F2DBD"
                      fontSize="11"
                      fontFamily="Poppins, sans-serif"
                    >
                      {item.agentMin}m
                    </text>

                    <text
                      x={centerX}
                      y={178}
                      textAnchor="middle"
                      fill="#171123"
                      fontSize="11"
                      fontFamily="Poppins, sans-serif"
                    >
                      {shortName} ({item.count})
                    </text>
                  </g>
                );
              })}
            </svg>
          </div>
        </div>
      )}

      {/* Projected Ticket Comparison Table */}
      {overview && comparisonRows.length > 0 && (
        <div className="bg-rn-surface border border-rn-border rounded-[12px] shadow-sm overflow-hidden">
          <div className="px-4 py-3 border-b border-rn-border flex items-center justify-between">
            <h2 className="text-[15px] font-semibold text-rn-ink">Projected Ticket Comparison</h2>
            <span className="px-2.5 py-0.5 rounded-[6px] bg-rn-primary-container text-rn-primary border border-rn-primary-border text-[11px] font-medium">
              ESTIMATED
            </span>
          </div>
          <div className="overflow-x-auto">
            <table className="w-full text-left border-collapse">
              <thead className="bg-rn-surface-muted border-b border-rn-border">
                <tr>
                  <th className="px-4 py-2.5 text-[11px] font-semibold text-rn-ink-variant uppercase">
                    Ticket
                  </th>
                  <th className="px-4 py-2.5 text-[11px] font-semibold text-rn-ink-variant uppercase">
                    Category
                  </th>
                  <th className="px-4 py-2.5 text-[11px] font-semibold text-rn-ink-variant uppercase">
                    Human Effort
                  </th>
                  <th className="px-4 py-2.5 text-[11px] font-semibold text-rn-ink-variant uppercase">
                    Estimated Agent
                  </th>
                  <th className="px-4 py-2.5 text-[11px] font-semibold text-rn-ink-variant uppercase">
                    Projected Difference
                  </th>
                  <th className="px-4 py-2.5 text-[11px] font-semibold text-rn-ink-variant uppercase">
                    Confidence
                  </th>
                </tr>
              </thead>
              <tbody className="divide-y divide-rn-border">
                {comparisonRows.slice(0, 25).map((row) => {
                  const conf = getConfidenceStyle(row.confidence);
                  return (
                    <tr
                      key={row.ticket_id}
                      onClick={() => openTicketDrilldown(row.ticket_id)}
                      className="hover:bg-rn-surface-muted/60 cursor-pointer transition-colors"
                    >
                      <td className="px-4 py-3 whitespace-nowrap">
                        <span className="font-sourcecode text-[12px] font-medium text-rn-primary">
                          {row.ticket_id}
                        </span>
                      </td>
                      <td className="px-4 py-3 text-[13px] text-rn-ink">{row.category}</td>
                      <td className="px-4 py-3 text-[13px] text-rn-ink tabular-nums">
                        {row.humanEffort}
                      </td>
                      <td className="px-4 py-3 text-[13px] text-rn-primary tabular-nums">
                        {row.agentEffort}
                      </td>
                      <td className="px-4 py-3 text-[13px] text-rn-success-text tabular-nums font-medium">
                        {row.diff}
                      </td>
                      <td className="px-4 py-3 whitespace-nowrap">
                        <span
                          className={`px-2 py-0.5 rounded-[6px] border text-[12px] font-medium ${conf.cls}`}
                        >
                          {conf.label}
                        </span>
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        </div>
      )}

      {/* Ticket Drill-Down Modal */}
      {(drilldownTicket || drilldownLoading) && (
        <div
          className="fixed inset-0 z-50 flex items-center justify-center p-4 bg-rn-ink/40"
          onClick={() => setDrilldownTicket(null)}
        >
          <div
            onClick={(e) => e.stopPropagation()}
            className="bg-rn-surface rounded-[12px] border border-rn-border max-w-3xl w-full shadow-lg overflow-hidden"
          >
            <div className="p-5 border-b border-rn-border flex items-start justify-between gap-4">
              <div>
                <span className="font-sourcecode font-semibold text-rn-primary text-[13px]">
                  {drilldownTicket?.ticket_id || 'Loading...'}
                </span>
                <h3 className="text-[15px] font-semibold text-rn-ink mt-1">
                  {drilldownTicket?.title}
                </h3>
              </div>
              <button
                type="button"
                onClick={() => setDrilldownTicket(null)}
                className="p-1.5 rounded-[6px] border border-rn-border text-rn-ink-secondary hover:text-rn-ink hover:bg-rn-surface-muted cursor-pointer"
              >
                <X className="w-4 h-4" />
              </button>
            </div>

            {drilldownLoading ? (
              <div className="p-10 text-center text-[13px] text-rn-ink-secondary">
                Loading ticket assessment...
              </div>
            ) : (
              drilldownTicket && (
                <div className="p-5 space-y-4 max-h-[75vh] overflow-y-auto text-[12px]">
                  <div className="grid grid-cols-1 sm:grid-cols-2 gap-4">
                    <div className="p-3.5 rounded-[10px] bg-rn-surface-muted border border-rn-border space-y-1">
                      <div className="font-semibold text-rn-ink-variant uppercase text-[11px]">
                        Historical Human Effort
                      </div>
                      <div className="font-sourcecode font-semibold text-[15px] text-rn-ink">
                        {drilldownTicket.has_complete_dates
                          ? formatDuration(
                              drilldownTicket.human_effort?.duration_hours,
                              drilldownTicket.human_effort?.duration_minutes
                            )
                          : 'Missing Start/Complete Dates'}
                      </div>
                      <div className="text-rn-ink-secondary">
                        Type: <span className="font-sourcecode">{drilldownTicket.human_effort?.effort_data_type}</span>{' '}
                        · Provenance: <span className="font-sourcecode">{drilldownTicket.human_effort?.provenance}</span>
                      </div>
                    </div>

                    <div className="p-3.5 rounded-[10px] bg-rn-surface-muted border border-rn-border space-y-1">
                      <div className="font-semibold text-rn-ink-variant uppercase text-[11px]">
                        Actual AI Execution
                      </div>
                      <div className="font-sourcecode font-semibold text-[15px] text-rn-primary">
                        {drilldownTicket.execution_record?.outcome_category}
                      </div>
                      <div className="text-rn-ink-secondary">
                        {drilldownTicket.execution_record?.evidence_summary}
                      </div>
                    </div>
                  </div>

                  {drilldownTicket.capability_assessment && (
                    <div className="p-4 rounded-[10px] border border-rn-border bg-rn-surface-muted/50 space-y-3">
                      <div className="flex items-center justify-between flex-wrap gap-2">
                        <span className="font-semibold text-rn-ink">
                          Capability Assessment: {drilldownTicket.capability_assessment.capability_category} (
                          {drilldownTicket.capability_assessment.capability_score}/100)
                        </span>
                        <span className="font-sourcecode text-[11px] text-rn-ink-secondary">
                          Engine v{drilldownTicket.capability_assessment.evaluator_version}
                        </span>
                      </div>
                      <p className="text-rn-ink-secondary">
                        {drilldownTicket.capability_assessment.assessment_explanation}
                      </p>
                      <div className="grid grid-cols-1 sm:grid-cols-2 gap-2">
                        {(drilldownTicket.capability_assessment.factor_breakdown || []).map((f) => (
                          <div
                            key={f.factor}
                            className="p-2.5 rounded-[8px] bg-rn-surface border border-rn-border"
                          >
                            <div className="flex justify-between font-sourcecode font-semibold">
                              <span>{f.factor}</span>
                              <span
                                className={
                                  f.passed ? 'text-rn-success-text' : 'text-rn-warning-text'
                                }
                              >
                                {f.awarded}/{f.weight}
                              </span>
                            </div>
                            <div className="text-[11px] text-rn-ink-secondary mt-0.5">
                              {f.reason}
                            </div>
                          </div>
                        ))}
                      </div>
                    </div>
                  )}

                  {drilldownTicket.predictions && (
                    <div className="p-4 rounded-[10px] border border-rn-primary-border bg-rn-primary-container/30 space-y-3">
                      <div className="font-semibold text-rn-ink">Predictive Benchmark Evidence</div>
                      <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
                        {[
                          {
                            label: 'Human Active Effort Prediction',
                            ev: drilldownTicket.predictions.human_effort_prediction,
                          },
                          {
                            label: 'AI Agent Execution Prediction',
                            ev: drilldownTicket.predictions.agent_execution_prediction,
                          },
                        ].map(
                          ({ label, ev }) =>
                            ev && (
                              <div
                                key={label}
                                className="p-3 rounded-[8px] bg-rn-surface border border-rn-border space-y-1.5"
                              >
                                <div className="flex items-center justify-between gap-2">
                                  <span className="font-semibold text-rn-ink text-[12px]">
                                    {label}
                                  </span>
                                  <span className="px-2 py-0.5 rounded-[6px] text-[10px] font-medium bg-rn-primary-container text-rn-primary border border-rn-primary-border">
                                    {ev.prediction_status}
                                  </span>
                                </div>
                                <div className="font-sourcecode font-semibold text-[14px] text-rn-primary">
                                  {ev.predicted_value !== null && ev.predicted_value !== undefined
                                    ? `${ev.predicted_value} ${ev.unit}`
                                    : ev.prediction_status}
                                  {ev.lower_interval !== null && ev.upper_interval !== null && (
                                    <span className="ml-2 text-[11px] font-normal text-rn-ink-secondary">
                                      (Range: {ev.lower_interval}–{ev.upper_interval}m)
                                    </span>
                                  )}
                                </div>
                                <div className="text-[11px] text-rn-ink-secondary">
                                  {ev.prediction_explanation}
                                </div>
                                <div className="text-[10px] font-sourcecode text-rn-ink-secondary">
                                  Method: {ev.prediction_method} · Conf: {ev.confidence} (
                                  {Math.round((ev.confidence_score || 0) * 100)}%) · Train n=
                                  {ev.training_sample_count}
                                </div>
                              </div>
                            )
                        )}
                      </div>
                    </div>
                  )}
                </div>
              )
            )}
          </div>
        </div>
      )}
    </div>
  );
}
