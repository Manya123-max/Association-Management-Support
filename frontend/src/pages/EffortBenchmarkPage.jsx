import React, { useState, useEffect, useRef } from 'react';
import {
  Upload,
  FileSpreadsheet,
  Bot,
  User,
  Search,
  Sparkles,
  BarChart3,
  AlertCircle,
  X,
  Layers,
  CheckCircle2,
  Clock,
  ChevronDown,
  ChevronRight,
  GitCompare,
  ShieldCheck,
  Lightbulb,
  Trash2,
  Info,
  Activity
} from 'lucide-react';
import { apiService } from '../services/apiService';
import { formatErrorMessage } from '../utils/notificationUtils';

const PROVENANCE_STYLES = {
  ACTUAL_TELEMETRY: 'bg-emerald-50 text-emerald-700 border-emerald-200',
  HUMAN_REPORTED: 'bg-blue-50 text-blue-700 border-blue-200',
  HISTORICAL_DATASET: 'bg-amber-50 text-amber-700 border-amber-200',
  ESTIMATED: 'bg-purple-50 text-purple-700 border-purple-200',
  SIMULATED: 'bg-slate-100 text-slate-600 border-slate-200',
  UNKNOWN: 'bg-slate-100 text-slate-500 border-slate-200'
};

const CAPABILITY_BADGE = {
  FULLY_AUTOMATABLE: { label: 'C1: Fully Automatable', cls: 'bg-emerald-50 text-emerald-700 border-emerald-200' },
  AI_ASSISTED: { label: 'C2: AI-Assisted', cls: 'bg-indigo-50 text-indigo-700 border-indigo-200' },
  HUMAN_DEPENDENT: { label: 'C3: Human-Dependent', cls: 'bg-amber-50 text-amber-700 border-amber-200' },
  UNKNOWN: { label: 'C4: Unknown', cls: 'bg-slate-100 text-slate-600 border-slate-200' }
};

const PRIORITY_BADGE = {
  HIGH: 'bg-rose-50 text-rose-700 border-rose-200',
  MEDIUM: 'bg-amber-50 text-amber-700 border-amber-200',
  LOW: 'bg-slate-100 text-slate-600 border-slate-200',
  NOT_YET_ASSESSABLE: 'bg-slate-50 text-slate-400 border-slate-200'
};

export function EffortBenchmarkPage() {
  const fileInputRef = useRef(null);
  const [datasets, setDatasets] = useState([]);
  const [activeDatasetId, setActiveDatasetId] = useState('');
  const [overview, setOverview] = useState(null);
  const [agentBenchmark, setAgentBenchmark] = useState(null);
  const [loading, setLoading] = useState(false);
  const [uploading, setUploading] = useState(false);
  const [errorMessage, setErrorMessage] = useState(null);
  const [activeTab, setActiveTab] = useState('capability'); // 'actual', 'capability', 'comparison', 'opportunity'
  const [isDragging, setIsDragging] = useState(false);

  // Filters
  const [filters, setFilters] = useState({
    cluster: 'ALL',
    capability_category: 'ALL',
    tier: 'ALL',
    priority: 'ALL',
    outcome: 'ALL',
    search: ''
  });

  // Expandable similar matches & Drill-down modal
  const [expandedJiraIds, setExpandedJiraIds] = useState({});
  const [drilldownTicket, setDrilldownTicket] = useState(null);
  const [drilldownLoading, setDrilldownLoading] = useState(false);

  useEffect(() => {
    loadInitialData();
  }, []);

  const loadInitialData = async () => {
    setLoading(true);
    try {
      const [list, agentData] = await Promise.all([
        apiService.listEffortDatasets(),
        apiService.getActualAgentBenchmark()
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
      console.warn('Failed to load Effort Benchmark 2.0:', err);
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
    const reset = { cluster: 'ALL', capability_category: 'ALL', tier: 'ALL', priority: 'ALL', outcome: 'ALL', search: '' };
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

  const formatDateShort = (iso) => {
    if (!iso) return '—';
    try {
      return new Date(iso).toLocaleDateString(undefined, { month: 'short', day: 'numeric', year: 'numeric' });
    } catch {
      return iso;
    }
  };

  const actualPerf = overview?.actual_ai_performance;
  const capCov = overview?.capability_coverage;
  const effortComp = overview?.human_vs_ai_comparison;
  const oppData = overview?.automation_opportunity;
  const predAnalytics = overview?.predictive_analytics;
  const filterOpts = overview?.filter_options || { clusters: [], priorities: [], tiers: [] };

  return (
    <div className="space-y-6 pb-12 font-sans">
      {/* Header */}
      <div className="flex flex-col md:flex-row md:items-center justify-between gap-4 bg-white p-5 rounded-2xl border border-slate-200/80 shadow-xs">
        <div>
          <div className="flex items-center gap-2.5 flex-wrap">
            <h1 className="text-2xl font-bold text-slate-900 tracking-tight">
              Effort Benchmark 2.0
            </h1>
            <span className="px-2.5 py-0.5 rounded-full text-[11px] font-semibold bg-purple-50 text-purple-700 border border-purple-200">
              AI Workforce &amp; Capability Analytics
            </span>
          </div>
          <p className="text-xs text-slate-500 mt-1">
            Separates verified AI execution performance, realistic capability coverage (C1–C4), provenance-tagged effort comparisons, and projected automation opportunities.
          </p>
        </div>

        <div className="flex items-center gap-2.5 flex-wrap shrink-0">
          <input
            ref={fileInputRef}
            type="file"
            accept=".xlsx,.xls,.csv,.tsv"
            className="hidden"
            onChange={(e) => handleFileUpload(e.target.files?.[0])}
          />
          <button
            onClick={() => fileInputRef.current?.click()}
            disabled={uploading}
            className="px-4 py-2 rounded-xl bg-purple-600 hover:bg-purple-700 text-white text-xs font-semibold shadow-xs flex items-center gap-2 disabled:opacity-50 transition-colors cursor-pointer"
          >
            <Upload className={`w-4 h-4 ${uploading ? 'animate-bounce' : ''}`} />
            {uploading ? 'Evaluating Dataset...' : 'Upload Historical Excel / CSV'}
          </button>
          {activeDatasetId && (
            <button
              onClick={handleDeleteDataset}
              className="p-2 rounded-xl border border-slate-200 text-slate-500 hover:text-rose-600 hover:border-rose-200 hover:bg-rose-50 transition-colors cursor-pointer"
              title="Delete active dataset"
            >
              <Trash2 className="w-4 h-4" />
            </button>
          )}
        </div>
      </div>

      {/* Error Banner */}
      {errorMessage && (
        <div className="p-3.5 rounded-xl bg-rose-50 border border-rose-200 text-rose-800 text-xs flex items-center justify-between gap-3">
          <div className="flex items-center gap-2">
            <AlertCircle className="w-4 h-4 text-rose-600 shrink-0" />
            <span>{errorMessage}</span>
          </div>
          <button onClick={() => setErrorMessage(null)} className="text-rose-500 hover:text-rose-700">
            <X className="w-4 h-4" />
          </button>
        </div>
      )}

      {/* Dataset Selector & Upload Dropzone */}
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
        className={`rounded-2xl border-2 border-dashed transition-all ${
          activeDatasetId ? 'p-4 border-slate-200 bg-white' : 'p-10 cursor-pointer border-slate-300 bg-white hover:border-purple-400'
        } ${isDragging ? 'border-purple-500 bg-purple-50/70' : ''}`}
      >
        <div className="flex flex-col md:flex-row md:items-center justify-between gap-4">
          <div className="flex items-center gap-3.5">
            <div className="w-10 h-10 rounded-xl bg-purple-50 text-purple-600 border border-purple-100 flex items-center justify-center shrink-0">
              <FileSpreadsheet className="w-5 h-5" />
            </div>
            <div>
              {overview ? (
                <>
                  <div className="flex items-center gap-2 flex-wrap">
                    <span className="text-sm font-bold text-slate-900">{overview.filename}</span>
                    <span className="px-2 py-0.5 rounded-full text-[10px] font-semibold bg-emerald-50 text-emerald-700 border border-emerald-200">
                      {overview.analysis_status}
                    </span>
                    <span className="text-xs text-slate-500">
                      {overview.filtered_tickets_count} of {overview.total_tickets_in_dataset} tickets shown
                    </span>
                  </div>
                  <div className="text-[11px] text-slate-400 mt-0.5 font-mono">
                    Uploaded {formatDateShort(overview.uploaded_at)} &bull; Mapped:{' '}
                    {Object.entries(overview.detected_columns || {}).map(([k, v]) => `${k}→"${v}"`).join(', ')}
                  </div>
                </>
              ) : (
                <>
                  <p className="text-sm font-semibold text-slate-800">
                    Drop a historical tickets Excel (.xlsx, .xls) or CSV file here to launch Effort Benchmark 2.0
                  </p>
                  <p className="text-xs text-slate-500 mt-0.5">
                    Supports duplicate-safe SHA-256 ingestion, deterministic 100-point capability scoring, and provenance-tagged comparisons.
                  </p>
                </>
              )}
            </div>
          </div>

          {datasets.length > 0 && (
            <div className="flex items-center gap-2 shrink-0">
              <span className="text-xs text-slate-500 font-medium">Dataset:</span>
              <select
                value={activeDatasetId}
                onChange={(e) => handleSelectDataset(e.target.value)}
                className="text-xs rounded-lg border border-slate-200 bg-slate-50 px-3 py-1.5 text-slate-800 font-medium"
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

      {/* Global Multi-Dimensional Filter Bar */}
      {overview && (
        <div className="bg-white p-3.5 rounded-2xl border border-slate-200/80 shadow-xs flex flex-wrap items-center gap-2.5">
          <div className="relative">
            <Search className="w-3.5 h-3.5 text-slate-400 absolute left-2.5 top-1/2 -translate-y-1/2" />
            <input
              type="text"
              value={filters.search}
              onChange={(e) => handleFilterChange('search', e.target.value)}
              placeholder="Search ticket ID or title..."
              className="pl-8 pr-3 py-1.5 text-xs rounded-lg border border-slate-200 bg-slate-50 focus:outline-hidden focus:border-purple-400 w-52"
            />
          </div>

          <select
            value={filters.cluster}
            onChange={(e) => handleFilterChange('cluster', e.target.value)}
            className="text-xs rounded-lg border border-slate-200 bg-slate-50 px-2.5 py-1.5 text-slate-700"
          >
            <option value="ALL">All Clusters</option>
            {filterOpts.clusters.map((c) => (
              <option key={c} value={c}>{c}</option>
            ))}
          </select>

          <select
            value={filters.capability_category}
            onChange={(e) => handleFilterChange('capability_category', e.target.value)}
            className="text-xs rounded-lg border border-slate-200 bg-slate-50 px-2.5 py-1.5 text-slate-700"
          >
            <option value="ALL">All Capabilities (C1–C4)</option>
            <option value="FULLY_AUTOMATABLE">C1: Fully Automatable</option>
            <option value="AI_ASSISTED">C2: AI-Assisted</option>
            <option value="HUMAN_DEPENDENT">C3: Human-Dependent</option>
            <option value="UNKNOWN">C4: Unknown</option>
          </select>

          <select
            value={filters.tier}
            onChange={(e) => handleFilterChange('tier', e.target.value)}
            className="text-xs rounded-lg border border-slate-200 bg-slate-50 px-2.5 py-1.5 text-slate-700"
          >
            <option value="ALL">All Tiers</option>
            {filterOpts.tiers.map((t) => (
              <option key={t} value={t}>{t}</option>
            ))}
          </select>

          <select
            value={filters.priority}
            onChange={(e) => handleFilterChange('priority', e.target.value)}
            className="text-xs rounded-lg border border-slate-200 bg-slate-50 px-2.5 py-1.5 text-slate-700"
          >
            <option value="ALL">All Priorities</option>
            {filterOpts.priorities.map((p) => (
              <option key={p} value={p}>{p}</option>
            ))}
          </select>

          {loading && <span className="text-xs text-purple-600 font-medium ml-auto">Updating...</span>}
        </div>
      )}

      {/* Four Major Tabs */}
      {overview && (
        <div className="bg-white rounded-2xl border border-slate-200/80 shadow-xs overflow-hidden">
          <div className="px-5 pt-3 border-b border-slate-200/80 flex items-center gap-4 overflow-x-auto bg-slate-50/50">
            {[
              { id: 'actual', label: '1. Actual AI Performance', icon: Activity },
              { id: 'capability', label: '2. AI Capability Coverage', icon: ShieldCheck },
              { id: 'comparison', label: '3. Human vs AI Effort', icon: GitCompare },
              { id: 'opportunity', label: '4. Automation Opportunity', icon: Lightbulb }
            ].map((tab) => {
              const Icon = tab.icon;
              const active = activeTab === tab.id;
              return (
                <button
                  key={tab.id}
                  onClick={() => setActiveTab(tab.id)}
                  className={`pb-3 px-2 text-xs font-semibold border-b-2 transition-colors flex items-center gap-1.5 whitespace-nowrap cursor-pointer ${
                    active
                      ? 'border-purple-600 text-purple-700'
                      : 'border-transparent text-slate-500 hover:text-slate-900'
                  }`}
                >
                  <Icon className="w-3.5 h-3.5" />
                  {tab.label}
                </button>
              );
            })}
          </div>

          <div className="p-5 space-y-6">
            {/* ==================== TAB 1: ACTUAL AI PERFORMANCE ==================== */}
            {activeTab === 'actual' && actualPerf && (
              <div className="space-y-6">
                {!actualPerf.has_actual_executions && (
                  <div className="p-4 rounded-xl bg-amber-50 border border-amber-200 text-amber-900 text-xs flex items-start gap-3">
                    <Info className="w-4 h-4 text-amber-600 shrink-0 mt-0.5" />
                    <div>
                      <div className="font-bold">No Verified Dataset Executions Yet</div>
                      <p className="mt-0.5 text-amber-800">{actualPerf.empty_state_message}</p>
                    </div>
                  </div>
                )}

                {/* KPI Grid */}
                <div className="grid grid-cols-2 sm:grid-cols-4 gap-4">
                  <div className="p-4 rounded-xl border border-slate-200 bg-slate-50/50">
                    <div className="text-[11px] font-bold uppercase text-slate-500">Tickets Evaluated</div>
                    <div className="text-2xl font-bold font-mono text-slate-900 mt-1">
                      {actualPerf.kpis.total_tickets_evaluated}
                    </div>
                    <div className="text-[11px] text-slate-500 mt-1">
                      {actualPerf.kpis.tickets_processed_by_agents} processed by agents
                    </div>
                  </div>

                  <div className="p-4 rounded-xl border border-slate-200 bg-slate-50/50">
                    <div className="text-[11px] font-bold uppercase text-slate-500">Autonomous Rate</div>
                    <div className="text-2xl font-bold font-mono text-emerald-600 mt-1">
                      {actualPerf.kpis.actual_autonomous_resolution_rate_pct !== null
                        ? `${actualPerf.kpis.actual_autonomous_resolution_rate_pct}%`
                        : 'Unavailable'}
                    </div>
                    <div className="text-[11px] text-slate-500 mt-1">
                      {actualPerf.kpis.autonomous_success_count} / {actualPerf.kpis.tickets_processed_by_agents} agent-evaluated
                    </div>
                  </div>

                  <div className="p-4 rounded-xl border border-slate-200 bg-slate-50/50">
                    <div className="text-[11px] font-bold uppercase text-slate-500">Avg Agent Execution</div>
                    <div className="text-2xl font-bold font-mono text-indigo-700 mt-1">
                      {actualPerf.kpis.avg_agent_execution_seconds !== null
                        ? `${actualPerf.kpis.avg_agent_execution_seconds}s`
                        : 'Unavailable'}
                    </div>
                    <div className="text-[11px] text-slate-500 mt-1">
                      Residual human: {actualPerf.kpis.avg_residual_human_minutes !== null ? `${actualPerf.kpis.avg_residual_human_minutes}m` : 'N/A'}
                    </div>
                  </div>

                  <div className="p-4 rounded-xl border border-slate-200 bg-slate-50/50">
                    <div className="text-[11px] font-bold uppercase text-slate-500">Human Work Displaced</div>
                    <div className="text-2xl font-bold font-mono text-purple-700 mt-1">
                      {actualPerf.kpis.human_effort_reduction_pct !== null
                        ? `${actualPerf.kpis.human_effort_reduction_pct}%`
                        : 'Unavailable'}
                    </div>
                    <div className="text-[11px] text-slate-500 mt-1">
                      Across {actualPerf.kpis.comparable_sample_size} comparable tickets
                    </div>
                  </div>
                </div>

                {/* Outcome Distribution */}
                <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
                  <div className="p-4 rounded-xl border border-slate-200">
                    <h3 className="text-xs font-bold uppercase tracking-wider text-slate-700 mb-3">
                      Dataset Execution Outcome Breakdown
                    </h3>
                    <div className="space-y-2">
                      {actualPerf.outcome_distribution.map((item) => {
                        const pct = actualPerf.kpis.total_tickets_evaluated > 0
                          ? Math.round((item.count / actualPerf.kpis.total_tickets_evaluated) * 100)
                          : 0;
                        return (
                          <div key={item.outcome} className="flex items-center justify-between text-xs">
                            <span className="font-mono text-slate-700">{item.outcome}</span>
                            <div className="flex items-center gap-2 w-48">
                              <div className="flex-1 h-2 rounded-full bg-slate-100 overflow-hidden">
                                <div className="h-full bg-indigo-500 rounded-full" style={{ width: `${pct}%` }} />
                              </div>
                              <span className="font-mono text-slate-600 w-12 text-right">{item.count}</span>
                            </div>
                          </div>
                        );
                      })}
                    </div>
                  </div>

                  {/* Workspace Real Solved Jira Tickets */}
                  <div className="p-4 rounded-xl border border-slate-200">
                    <h3 className="text-xs font-bold uppercase tracking-wider text-slate-700 mb-3">
                      Live Workspace Agent-Solved Jira Tickets ({(actualPerf.workspace_solved_jira_tickets || []).length})
                    </h3>
                    <div className="space-y-2 max-h-56 overflow-y-auto">
                      {(actualPerf.workspace_solved_jira_tickets || []).map((jt) => (
                        <div key={jt.ticket_id} className="p-2.5 rounded-lg bg-slate-50 border border-slate-100 flex items-center justify-between gap-2 text-xs">
                          <div className="min-w-0">
                            <span className="font-mono font-bold text-indigo-700">{jt.ticket_id}</span>
                            <span className="ml-2 text-slate-700 truncate">{jt.summary}</span>
                          </div>
                          <span className="font-mono text-[11px] font-semibold text-emerald-700 shrink-0">
                            {jt.agent_duration_seconds !== null ? `${jt.agent_duration_seconds}s` : 'Jira Resolved'}
                          </span>
                        </div>
                      ))}
                    </div>
                  </div>
                </div>
              </div>
            )}

            {/* ==================== TAB 2: AI CAPABILITY COVERAGE ==================== */}
            {activeTab === 'capability' && capCov && (
              <div className="space-y-6">
                {/* C1 - C4 KPI Cards */}
                <div className="grid grid-cols-2 lg:grid-cols-4 gap-4">
                  {capCov.distribution.map((d) => {
                    const badge = CAPABILITY_BADGE[d.category] || CAPABILITY_BADGE.UNKNOWN;
                    return (
                      <div key={d.category} className="p-4 rounded-xl border border-slate-200 bg-slate-50/40">
                        <span className={`inline-block px-2 py-0.5 rounded-full text-[10px] font-bold border ${badge.cls}`}>
                          {d.label}
                        </span>
                        <div className="my-2 flex items-baseline gap-2">
                          <span className="text-3xl font-bold font-mono text-slate-900">{d.pct}%</span>
                          <span className="text-xs text-slate-500 font-mono">({d.count} / {capCov.denominator})</span>
                        </div>
                      </div>
                    );
                  })}
                </div>

                {/* Coverage Summary Banner */}
                <div className="p-4 rounded-xl bg-indigo-50/70 border border-indigo-200 flex flex-wrap items-center justify-between gap-4 text-xs">
                  <div>
                    <strong className="text-indigo-900">AI Involvement Coverage:</strong>{' '}
                    <span className="font-mono font-bold text-indigo-700">{capCov.summary.ai_involvement_coverage_pct}%</span>{' '}
                    <span className="text-slate-600">
                      ({capCov.summary.fully_automatable_count + capCov.summary.ai_assisted_count} of {capCov.denominator} tickets can be autonomously handled or AI-assisted today)
                    </span>
                  </div>
                  <div>
                    <strong className="text-emerald-900">Autonomous Coverage (C1):</strong>{' '}
                    <span className="font-mono font-bold text-emerald-700">{capCov.summary.autonomous_coverage_pct}%</span>
                  </div>
                </div>

                {/* Coverage by Cluster & Capability Gaps */}
                <div className="grid grid-cols-1 lg:grid-cols-2 gap-5">
                  <div className="p-4 rounded-xl border border-slate-200">
                    <h3 className="text-xs font-bold uppercase tracking-wider text-slate-700 mb-3">
                      Capability Coverage by Cluster
                    </h3>
                    <div className="space-y-3">
                      {capCov.coverage_by_cluster.map((cl) => {
                        const t = Math.max(1, cl.total);
                        const p1 = Math.round((cl.FULLY_AUTOMATABLE / t) * 100);
                        const p2 = Math.round((cl.AI_ASSISTED / t) * 100);
                        const p3 = Math.round((cl.HUMAN_DEPENDENT / t) * 100);
                        const p4 = Math.max(0, 100 - p1 - p2 - p3);
                        return (
                          <div key={cl.cluster_name} className="space-y-1">
                            <div className="flex justify-between text-xs">
                              <span className="font-medium text-slate-800 truncate pr-2">{cl.cluster_name}</span>
                              <span className="font-mono text-slate-500 shrink-0">{cl.total} tickets</span>
                            </div>
                            <div className="h-2.5 w-full rounded-full bg-slate-100 overflow-hidden flex">
                              <div className="bg-emerald-500 h-full" style={{ width: `${p1}%` }} title={`C1: ${cl.FULLY_AUTOMATABLE}`} />
                              <div className="bg-indigo-500 h-full" style={{ width: `${p2}%` }} title={`C2: ${cl.AI_ASSISTED}`} />
                              <div className="bg-amber-400 h-full" style={{ width: `${p3}%` }} title={`C3: ${cl.HUMAN_DEPENDENT}`} />
                              <div className="bg-slate-300 h-full" style={{ width: `${p4}%` }} title={`C4: ${cl.UNKNOWN}`} />
                            </div>
                          </div>
                        );
                      })}
                    </div>
                  </div>

                  <div className="p-4 rounded-xl border border-slate-200">
                    <h3 className="text-xs font-bold uppercase tracking-wider text-slate-700 mb-3">
                      Top Capability Gaps &amp; Score Distribution
                    </h3>
                    <div className="grid grid-cols-4 gap-2 mb-4">
                      {capCov.score_distribution.map((b) => (
                        <div key={b.range} className="p-2 rounded-lg bg-slate-50 border border-slate-100 text-center">
                          <div className="text-[10px] font-mono text-slate-500">Score {b.range}</div>
                          <div className="text-sm font-bold font-mono text-slate-800">{b.count}</div>
                        </div>
                      ))}
                    </div>
                    <div className="space-y-1.5">
                      {capCov.capability_gaps.slice(0, 6).map((g) => (
                        <div key={g.gap} className="flex items-center justify-between text-xs p-2 rounded-lg bg-slate-50">
                          <span className="font-mono text-slate-700 truncate pr-2">{g.gap}</span>
                          <span className="font-mono font-semibold text-amber-700 shrink-0">{g.count} ({g.pct}%)</span>
                        </div>
                      ))}
                    </div>
                  </div>
                </div>

                {/* Assessed Tickets Table (Click for Drill-Down) */}
                <div className="border border-slate-200 rounded-xl overflow-hidden">
                  <div className="px-4 py-2.5 bg-slate-50 border-b border-slate-200 flex justify-between items-center text-xs">
                    <span className="font-bold text-slate-700">Evaluated Tickets (Click any row for Drill-Down)</span>
                    <span className="text-slate-500">Showing up to 100 rows</span>
                  </div>
                  <div className="overflow-x-auto">
                    <table className="w-full text-left text-xs">
                      <thead className="bg-slate-50 text-slate-500 uppercase text-[10px] font-bold border-b border-slate-200">
                        <tr>
                          <th className="py-2.5 px-4">Ticket</th>
                          <th className="py-2.5 px-3">Cluster &amp; Specialist</th>
                          <th className="py-2.5 px-3">Capability Category</th>
                          <th className="py-2.5 px-3">Score</th>
                          <th className="py-2.5 px-4">Primary Gap / Gate</th>
                        </tr>
                      </thead>
                      <tbody className="divide-y divide-slate-100">
                        {(overview.tickets_preview || []).slice(0, 100).map((t) => {
                          const ca = t.capability_assessment || {};
                          const badge = CAPABILITY_BADGE[ca.capability_category] || CAPABILITY_BADGE.UNKNOWN;
                          return (
                            <tr
                              key={t.ticket_id}
                              onClick={() => openTicketDrilldown(t.ticket_id)}
                              className="hover:bg-purple-50/40 cursor-pointer transition-colors"
                            >
                              <td className="py-2.5 px-4 max-w-xs">
                                <span className="font-mono font-bold text-purple-700">{t.ticket_id}</span>
                                <div className="text-slate-800 font-medium truncate">{t.title}</div>
                              </td>
                              <td className="py-2.5 px-3">
                                <div className="text-slate-800 truncate max-w-[200px]">{ca.cluster_name}</div>
                                <div className="text-[11px] text-slate-400">{ca.specialist_agent || 'Unassigned'} ({ca.governance_tier})</div>
                              </td>
                              <td className="py-2.5 px-3 whitespace-nowrap">
                                <span className={`px-2 py-0.5 rounded-full text-[10px] font-bold border ${badge.cls}`}>
                                  {badge.label}
                                </span>
                              </td>
                              <td className="py-2.5 px-3 font-mono font-bold text-slate-800">
                                {ca.capability_score}/100
                              </td>
                              <td className="py-2.5 px-4 text-[11px] text-slate-500 max-w-xs truncate">
                                {(ca.missing_capabilities || []).join(', ') || ca.required_human_involvement}
                              </td>
                            </tr>
                          );
                        })}
                      </tbody>
                    </table>
                  </div>
                </div>
              </div>
            )}

            {/* ==================== TAB 3: HUMAN vs AI EFFORT COMPARISON ==================== */}
            {activeTab === 'comparison' && effortComp && (
              <div className="space-y-6">
                {/* Provenance-Tagged Metrics */}
                <div className="grid grid-cols-1 md:grid-cols-3 gap-4">
                  {(effortComp.provenance_metrics || []).map((pm) => (
                    <div key={pm.metric} className="p-4 rounded-xl border border-slate-200 bg-slate-50/40">
                      <div className="flex items-center justify-between gap-2">
                        <span className="text-xs font-bold text-slate-700">{pm.metric}</span>
                        <span className={`px-2 py-0.5 rounded-full text-[10px] font-semibold border ${PROVENANCE_STYLES[pm.source] || PROVENANCE_STYLES.UNKNOWN}`}>
                          {pm.source}
                        </span>
                      </div>
                      <div className="text-2xl font-bold font-mono text-slate-900 my-2">{pm.value}</div>
                      <div className="text-[11px] text-slate-500">
                        Sample size: <strong>{pm.sample_size}</strong> &bull; {pm.note}
                      </div>
                    </div>
                  ))}
                </div>

                {/* Fair Cohort Comparison by Cluster */}
                <div className="border border-slate-200 rounded-xl overflow-hidden">
                  <div className="px-4 py-2.5 bg-slate-50 border-b border-slate-200 flex items-center justify-between gap-2 flex-wrap text-xs">
                    <span className="font-bold text-slate-700">Fair Cohort Comparison by Cluster (Grouped to prevent comparing unrelated ticket types)</span>
                    <span className="text-[11px] text-slate-500 font-mono">n = number of tickets in cohort with that measurement</span>
                  </div>
                  <div className="overflow-x-auto">
                    <table className="w-full text-left text-xs">
                      <thead className="bg-slate-50 text-slate-500 uppercase text-[10px] font-bold border-b border-slate-200">
                        <tr>
                          <th className="py-2.5 px-4">Cluster Cohort</th>
                          <th className="py-2.5 px-3">Tickets</th>
                          <th className="py-2.5 px-3">Human Resolution Duration</th>
                          <th className="py-2.5 px-3">Human Active Effort</th>
                          <th className="py-2.5 px-3">Actual Agent Time</th>
                          <th className="py-2.5 px-4">Work Displaced</th>
                        </tr>
                      </thead>
                      <tbody className="divide-y divide-slate-100">
                        {(effortComp.cohort_comparisons || []).map((c) => (
                          <tr key={c.cluster_name} className="hover:bg-slate-50">
                            <td className="py-2.5 px-4 font-medium text-slate-800">{c.cluster_name}</td>
                            <td className="py-2.5 px-3 font-mono">{c.ticket_count}</td>
                            <td className="py-2.5 px-3 font-mono text-amber-700">
                              {c.human_resolution_duration_avg_hours !== null
                                ? `${c.human_resolution_duration_avg_hours}h (n=${c.human_resolution_duration_samples})`
                                : 'Unavailable'}
                            </td>
                            <td className="py-2.5 px-3 font-mono text-blue-700">
                              {c.human_active_effort_avg_minutes !== null
                                ? `${c.human_active_effort_avg_minutes}m (n=${c.human_active_effort_samples})`
                                : c.predicted_human_effort_avg_minutes !== null && c.predicted_human_effort_avg_minutes !== undefined
                                  ? <span className="text-purple-700">~{c.predicted_human_effort_avg_minutes}m <span className="text-[10px] text-purple-500">(Predicted, n={c.predicted_human_effort_samples})</span></span>
                                  : 'Not reported'}
                            </td>
                            <td className="py-2.5 px-3 font-mono text-indigo-700">
                              {c.actual_agent_avg_seconds !== null ? (
                                <div>
                                  <span>{c.actual_agent_avg_seconds}s (n={c.actual_agent_samples})</span>
                                  {c.predicted_agent_avg_minutes !== null && c.predicted_agent_avg_minutes !== undefined && (
                                    <div className="text-[10px] text-purple-600">
                                      ~{c.predicted_agent_avg_minutes}m pred (n={c.predicted_agent_samples})
                                    </div>
                                  )}
                                </div>
                              ) : c.predicted_agent_avg_minutes !== null && c.predicted_agent_avg_minutes !== undefined ? (
                                <span className="text-purple-700">~{c.predicted_agent_avg_minutes}m <span className="text-[10px] text-purple-500">(Predicted, n={c.predicted_agent_samples})</span></span>
                              ) : (
                                'No timed runs'
                              )}
                            </td>
                            <td className="py-2.5 px-4 font-mono font-bold">
                              {c.avg_effort_displaced_minutes !== null ? (
                                <span className={c.avg_effort_displaced_minutes >= 0 ? 'text-emerald-700' : 'text-rose-700'}>
                                  {c.avg_effort_displaced_minutes >= 0 ? `+${c.avg_effort_displaced_minutes}m` : `${c.avg_effort_displaced_minutes}m`} (n={c.comparable_samples})
                                </span>
                              ) : (
                                <span className="text-slate-400 font-normal">Unavailable</span>
                              )}
                            </td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                </div>

                {/* Predictive Benchmark Engine Summary & Model Reliability */}
                {predAnalytics?.summary && (
                  <div className="p-4 rounded-xl border border-purple-200/80 bg-purple-50/30 space-y-4">
                    <div className="flex items-center justify-between flex-wrap gap-2">
                      <div>
                        <h4 className="text-xs font-bold text-purple-950 uppercase tracking-wider">
                          Predictive Benchmark Coverage &amp; Model Reliability
                        </h4>
                        <p className="text-[11px] text-purple-800/80 mt-0.5">
                          Evidence-based predictions for missing human active effort and unexecuted AI tickets. Strictly separated from realized actuals.
                        </p>
                      </div>
                      <span className="px-2.5 py-0.5 rounded-full text-[10px] font-semibold bg-purple-100 text-purple-800 border border-purple-200">
                        PREDICTIVE ENGINE
                      </span>
                    </div>

                    <div className="grid grid-cols-2 sm:grid-cols-4 gap-3 text-xs">
                      <div className="p-3 rounded-lg bg-white border border-slate-200">
                        <div className="text-[10px] font-bold uppercase text-slate-500">Human Effort Coverage</div>
                        <div className="font-mono font-bold text-slate-900 mt-1">
                          {predAnalytics.summary.human_actual_available || 0} actual &bull; {predAnalytics.summary.human_predicted || 0} predicted
                        </div>
                        <div className="text-[10px] text-slate-500 mt-0.5">
                          {predAnalytics.summary.human_skipped_insufficient || 0} insufficient data
                        </div>
                      </div>
                      <div className="p-3 rounded-lg bg-white border border-slate-200">
                        <div className="text-[10px] font-bold uppercase text-slate-500">AI Execution Coverage</div>
                        <div className="font-mono font-bold text-indigo-700 mt-1">
                          {predAnalytics.summary.agent_actual_available || 0} actual &bull; {predAnalytics.summary.agent_predicted || 0} predicted
                        </div>
                        <div className="text-[10px] text-slate-500 mt-0.5">
                          {predAnalytics.summary.agent_skipped_unsupported || 0} unsupported &bull; {predAnalytics.summary.agent_skipped_insufficient || 0} no telemetry
                        </div>
                      </div>
                      <div className="p-3 rounded-lg bg-white border border-slate-200">
                        <div className="text-[10px] font-bold uppercase text-slate-500">Human Effort Model</div>
                        <div className="font-mono font-semibold text-slate-800 mt-1 truncate">
                          {predAnalytics.models?.human_effort?.model_type || 'insufficient_data'}
                        </div>
                        <div className="text-[10px] text-slate-500 mt-0.5">
                          MAE: {predAnalytics.models?.human_effort?.validation_metrics?.mae ?? 'N/A'}m &bull; n={predAnalytics.models?.human_effort?.training_sample_count ?? 0}
                        </div>
                      </div>
                      <div className="p-3 rounded-lg bg-white border border-slate-200">
                        <div className="text-[10px] font-bold uppercase text-slate-500">Agent Time Model</div>
                        <div className="font-mono font-semibold text-slate-800 mt-1 truncate">
                          {predAnalytics.models?.agent_execution?.model_type || 'insufficient_data'}
                        </div>
                        <div className="text-[10px] text-slate-500 mt-0.5">
                          Validated Outcomes: {predAnalytics.accuracy?.total_validated_outcomes ?? 0}
                        </div>
                      </div>
                    </div>

                    {(predAnalytics.summary.skip_reasons || []).length > 0 && (
                      <div className="text-[11px] text-amber-800 bg-amber-50/80 border border-amber-200 rounded-lg p-2.5 space-y-1">
                        {predAnalytics.summary.skip_reasons.map((sr, i) => (
                          <div key={i}>&bull; <strong>{sr.ticket_count} ticket(s)</strong> skipped: {sr.reason}</div>
                        ))}
                      </div>
                    )}

                    {(predAnalytics.projected_comparisons || []).length > 0 && (
                      <div className="border border-purple-200 rounded-lg overflow-hidden bg-white">
                        <div className="px-3 py-2 bg-purple-50/70 border-b border-purple-100 flex items-center justify-between text-[11px]">
                          <span className="font-bold text-purple-950">Projected Human vs. Agent Comparison (Estimated Only — Not Realized Savings)</span>
                          <span className="px-2 py-0.5 rounded-full bg-amber-50 text-amber-700 border border-amber-200 text-[10px] font-semibold">PROJECTED</span>
                        </div>
                        <div className="overflow-x-auto max-h-56">
                          <table className="w-full text-left text-xs">
                            <thead className="bg-slate-50 text-slate-500 uppercase text-[10px] font-bold border-b border-slate-200">
                              <tr>
                                <th className="py-2 px-3">Ticket</th>
                                <th className="py-2 px-3">Human Effort</th>
                                <th className="py-2 px-3">Predicted Agent Time</th>
                                <th className="py-2 px-3">Projected Difference</th>
                                <th className="py-2 px-3">Confidence</th>
                              </tr>
                            </thead>
                            <tbody className="divide-y divide-slate-100">
                              {predAnalytics.projected_comparisons.slice(0, 15).map((pr) => (
                                <tr key={pr.ticket_id} className="hover:bg-slate-50 cursor-pointer" onClick={() => handleOpenDrilldown(pr.ticket_id)}>
                                  <td className="py-2 px-3 font-mono font-bold text-purple-700">{pr.ticket_id}</td>
                                  <td className="py-2 px-3 font-mono">
                                    {pr.human_effort_minutes}m <span className="text-[10px] text-slate-400">({pr.human_provenance})</span>
                                  </td>
                                  <td className="py-2 px-3 font-mono text-indigo-700">
                                    {pr.predicted_agent_minutes}m <span className="text-[10px] text-slate-400">({pr.agent_provenance})</span>
                                  </td>
                                  <td className="py-2 px-3 font-mono font-semibold text-purple-700">
                                    ~{pr.projected_difference_minutes}m <span className="text-[10px] text-slate-400">(ESTIMATED)</span>
                                  </td>
                                  <td className="py-2 px-3 text-[11px]">{pr.agent_confidence || pr.human_confidence || 'LOW'}</td>
                                </tr>
                              ))}
                            </tbody>
                          </table>
                        </div>
                      </div>
                    )}
                  </div>
                )}

                {/* Similar-Ticket Supporting Evidence */}
                {effortComp.similarity_supporting_evidence?.jira_matches && (
                  <div className="border border-slate-200 rounded-xl overflow-hidden">
                    <div className="px-4 py-2.5 bg-slate-50 border-b border-slate-200 flex items-center justify-between text-xs">
                      <span className="font-bold text-slate-700">
                        Similar-Ticket Supporting Evidence (Historical Similarity Only — Not Proof of Capability)
                      </span>
                      <span className="px-2 py-0.5 rounded-full bg-amber-50 text-amber-700 border border-amber-200 text-[10px] font-semibold">
                        Supporting Evidence
                      </span>
                    </div>
                    <div className="divide-y divide-slate-100">
                      {effortComp.similarity_supporting_evidence.jira_matches.map((m) => {
                        const expanded = !!expandedJiraIds[m.jira_ticket_id];
                        return (
                          <div key={m.jira_ticket_id} className="bg-white">
                            <div
                              onClick={() => m.similar_matches_count > 0 && setExpandedJiraIds((p) => ({ ...p, [m.jira_ticket_id]: !p[m.jira_ticket_id] }))}
                              className={`p-3.5 flex items-center justify-between gap-4 text-xs ${m.similar_matches_count > 0 ? 'cursor-pointer hover:bg-slate-50' : ''}`}
                            >
                              <div className="flex items-center gap-2 min-w-0">
                                {m.similar_matches_count > 0 ? (expanded ? <ChevronDown className="w-4 h-4 text-slate-400" /> : <ChevronRight className="w-4 h-4 text-slate-400" />) : <span className="w-4" />}
                                <span className="font-mono font-bold text-indigo-700">{m.jira_ticket_id}</span>
                                <span className="text-slate-800 truncate">{m.jira_summary}</span>
                              </div>
                              <div className="flex items-center gap-4 shrink-0 font-mono">
                                <span className="text-slate-500">{m.similar_matches_count} similar Excel rows</span>
                                <span className="text-amber-700 font-semibold">
                                  {m.similar_human_avg_hours !== null ? `${m.similar_human_avg_hours}h duration` : '—'}
                                </span>
                              </div>
                            </div>
                            {expanded && m.similar_matches_count > 0 && (
                              <div className="px-10 pb-3 pt-1 bg-slate-50/70 space-y-1.5">
                                {m.similar_excel_tickets.map((et) => (
                                  <div key={et.excel_ticket_id} className="p-2 rounded-lg bg-white border border-slate-200 flex items-center justify-between text-xs">
                                    <div className="min-w-0 pr-3">
                                      <span className="font-mono font-bold text-purple-700">{et.excel_ticket_id}</span>
                                      <span className="ml-2 text-slate-700">{et.excel_title}</span>
                                      <span className="ml-2 px-1.5 py-0.5 rounded-full bg-purple-50 text-purple-700 text-[10px] font-mono">
                                        {et.similarity_pct}% match
                                      </span>
                                    </div>
                                    <span className="font-mono text-amber-700 shrink-0">
                                      {et.has_complete_dates ? formatDuration(et.duration_hours, et.duration_minutes) : 'Missing dates'}
                                    </span>
                                  </div>
                                ))}
                              </div>
                            )}
                          </div>
                        );
                      })}
                    </div>
                  </div>
                )}
              </div>
            )}

            {/* ==================== TAB 4: AUTOMATION OPPORTUNITY ==================== */}
            {activeTab === 'opportunity' && oppData && (
              <div className="space-y-6">
                <div className="p-4 rounded-xl bg-purple-50 border border-purple-200 text-purple-900 text-xs flex items-start gap-3">
                  <Lightbulb className="w-4 h-4 text-purple-600 shrink-0 mt-0.5" />
                  <div>
                    <div className="font-bold">{oppData.banner_label}</div>
                    <p className="mt-0.5 text-purple-800">
                      Opportunity rankings are decision-support projections for future automation investments (C2 AI-Assisted, C3 Human-Dependent, C4 Unknown), not realized savings or execution guarantees.
                    </p>
                  </div>
                </div>

                {/* Opportunity KPIs */}
                <div className="grid grid-cols-2 sm:grid-cols-4 gap-4">
                  <div className="p-4 rounded-xl border border-slate-200 bg-slate-50/40">
                    <div className="text-[11px] font-bold uppercase text-slate-500">AI-Assisted Volume</div>
                    <div className="text-2xl font-bold font-mono text-indigo-700 mt-1">
                      {oppData.summary.assisted_ticket_volume}
                    </div>
                    <div className="text-[11px] text-slate-500 mt-1">Partial AI coverage today</div>
                  </div>
                  <div className="p-4 rounded-xl border border-slate-200 bg-slate-50/40">
                    <div className="text-[11px] font-bold uppercase text-slate-500">Unsupported Volume</div>
                    <div className="text-2xl font-bold font-mono text-amber-700 mt-1">
                      {oppData.summary.unsupported_ticket_volume}
                    </div>
                    <div className="text-[11px] text-slate-500 mt-1">Requires new capabilities</div>
                  </div>
                  <div className="p-4 rounded-xl border border-slate-200 bg-slate-50/40">
                    <div className="text-[11px] font-bold uppercase text-slate-500">Projected Savings</div>
                    <div className="text-2xl font-bold font-mono text-purple-700 mt-1">
                      {oppData.summary.total_projected_saving_hours !== null
                        ? `~${oppData.summary.total_projected_saving_hours}h`
                        : 'Insufficient data'}
                    </div>
                    <div className="text-[11px] text-slate-500 mt-1">
                      {oppData.summary.assessable_groups_count} assessable / {oppData.summary.insufficient_data_groups_count} unassessable
                    </div>
                  </div>
                  <div className="p-4 rounded-xl border border-slate-200 bg-slate-50/40">
                    <div className="text-[11px] font-bold uppercase text-slate-500">High Priority Gaps</div>
                    <div className="text-2xl font-bold font-mono text-rose-600 mt-1">
                      {oppData.summary.high_priority_count}
                    </div>
                    <div className="text-[11px] text-slate-500 mt-1">
                      {oppData.summary.medium_priority_count} Med &bull; {oppData.summary.low_priority_count} Low
                    </div>
                  </div>
                </div>

                {/* Opportunity Ranking Table */}
                <div className="border border-slate-200 rounded-xl overflow-hidden">
                  <div className="overflow-x-auto">
                    <table className="w-full text-left text-xs">
                      <thead className="bg-slate-50 text-slate-500 uppercase text-[10px] font-bold border-b border-slate-200">
                        <tr>
                          <th className="py-2.5 px-4">Priority</th>
                          <th className="py-2.5 px-3">Cluster / Subtype</th>
                          <th className="py-2.5 px-3">Capability Gap</th>
                          <th className="py-2.5 px-3">Volume</th>
                          <th className="py-2.5 px-3">Projected Opportunity</th>
                          <th className="py-2.5 px-4">Recommended Investment</th>
                        </tr>
                      </thead>
                      <tbody className="divide-y divide-slate-100">
                        {(oppData.opportunities || []).map((o) => (
                          <tr key={o.opportunity_id} className="hover:bg-slate-50">
                            <td className="py-2.5 px-4 whitespace-nowrap">
                              <span className={`px-2 py-0.5 rounded-full text-[10px] font-bold border ${PRIORITY_BADGE[o.priority] || PRIORITY_BADGE.LOW}`}>
                                {o.priority}
                              </span>
                            </td>
                            <td className="py-2.5 px-3">
                              <div className="font-medium text-slate-800">{o.subtype}</div>
                              <div className="text-[11px] text-slate-400 truncate max-w-[180px]">{o.cluster_name}</div>
                            </td>
                            <td className="py-2.5 px-3 font-mono text-[11px] text-amber-700">{o.capability_gap}</td>
                            <td className="py-2.5 px-3 font-mono">{o.historical_ticket_volume}</td>
                            <td className="py-2.5 px-3 text-slate-700">
                              <div className="font-mono font-semibold">{o.potential_saving_label}</div>
                              <div className="text-[10px] text-slate-400">Complexity: {o.implementation_complexity} &bull; Conf: {Math.round(o.confidence * 100)}%</div>
                            </td>
                            <td className="py-2.5 px-4 text-slate-600 max-w-xs">{o.recommended_capability_improvement}</td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                </div>
              </div>
            )}
          </div>
        </div>
      )}

      {/* Ticket Drill-Down Modal */}
      {(drilldownTicket || drilldownLoading) && (
        <div className="fixed inset-0 z-50 flex items-center justify-center p-4 bg-slate-900/60 backdrop-blur-xs">
          <div className="bg-white rounded-2xl border border-slate-200 max-w-3xl w-full shadow-2xl overflow-hidden">
            <div className="p-5 border-b border-slate-100 flex items-start justify-between gap-4">
              <div>
                <span className="font-mono font-bold text-purple-700 text-sm">
                  {drilldownTicket?.ticket_id || 'Loading...'}
                </span>
                <h3 className="text-base font-bold text-slate-900 mt-1">{drilldownTicket?.title}</h3>
              </div>
              <button onClick={() => setDrilldownTicket(null)} className="text-slate-400 hover:text-slate-600">
                <X className="w-5 h-5" />
              </button>
            </div>

            {drilldownLoading ? (
              <div className="p-10 text-center text-xs text-slate-500">Loading ticket assessment...</div>
            ) : drilldownTicket && (
              <div className="p-5 space-y-4 max-h-[75vh] overflow-y-auto text-xs">
                <div className="grid grid-cols-1 sm:grid-cols-2 gap-4">
                  <div className="p-3.5 rounded-xl bg-slate-50 border border-slate-200 space-y-1">
                    <div className="font-bold text-slate-700 uppercase text-[10px]">Historical Human Effort</div>
                    <div className="font-mono font-bold text-base text-slate-900">
                      {drilldownTicket.has_complete_dates
                        ? formatDuration(drilldownTicket.human_effort?.duration_hours, drilldownTicket.human_effort?.duration_minutes)
                        : 'Missing Start/Complete Dates'}
                    </div>
                    <div className="text-slate-500">
                      Type: <span className="font-mono">{drilldownTicket.human_effort?.effort_data_type}</span> &bull; Provenance: <span className="font-mono">{drilldownTicket.human_effort?.provenance}</span>
                    </div>
                  </div>

                  <div className="p-3.5 rounded-xl bg-slate-50 border border-slate-200 space-y-1">
                    <div className="font-bold text-slate-700 uppercase text-[10px]">Actual AI Execution</div>
                    <div className="font-mono font-bold text-base text-indigo-700">
                      {drilldownTicket.execution_record?.outcome_category}
                    </div>
                    <div className="text-slate-500">{drilldownTicket.execution_record?.evidence_summary}</div>
                  </div>
                </div>

                {/* Capability Assessment Breakdown */}
                {drilldownTicket.capability_assessment && (
                  <div className="p-4 rounded-xl border border-indigo-100 bg-indigo-50/30 space-y-3">
                    <div className="flex items-center justify-between flex-wrap gap-2">
                      <span className="font-bold text-indigo-950">
                        Capability Assessment: {drilldownTicket.capability_assessment.capability_category} ({drilldownTicket.capability_assessment.capability_score}/100)
                      </span>
                      <span className="font-mono text-[11px] text-slate-500">
                        Engine v{drilldownTicket.capability_assessment.evaluator_version}
                      </span>
                    </div>
                    <p className="text-slate-700">{drilldownTicket.capability_assessment.assessment_explanation}</p>
                    <div className="grid grid-cols-1 sm:grid-cols-2 gap-2">
                      {(drilldownTicket.capability_assessment.factor_breakdown || []).map((f) => (
                        <div key={f.factor} className="p-2 rounded-lg bg-white border border-slate-200">
                          <div className="flex justify-between font-mono font-semibold">
                            <span>{f.factor}</span>
                            <span className={f.passed ? 'text-emerald-700' : 'text-amber-700'}>{f.awarded}/{f.weight}</span>
                          </div>
                          <div className="text-[11px] text-slate-500 mt-0.5">{f.reason}</div>
                        </div>
                      ))}
                    </div>
                  </div>
                )}

                {/* Predictive Benchmark Evidence */}
                {drilldownTicket.predictions && (
                  <div className="p-4 rounded-xl border border-purple-200 bg-purple-50/30 space-y-3">
                    <div className="font-bold text-purple-950">Predictive Benchmark Evidence</div>
                    <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
                      {[
                        { label: 'Human Active Effort Prediction', ev: drilldownTicket.predictions.human_effort_prediction },
                        { label: 'AI Agent Execution Prediction', ev: drilldownTicket.predictions.agent_execution_prediction }
                      ].map(({ label, ev }) => ev && (
                        <div key={label} className="p-3 rounded-lg bg-white border border-slate-200 space-y-1.5">
                          <div className="flex items-center justify-between gap-2">
                            <span className="font-bold text-slate-800 text-[11px]">{label}</span>
                            <span className="px-2 py-0.5 rounded-full text-[10px] font-semibold bg-purple-50 text-purple-700 border border-purple-200">
                              {ev.prediction_status}
                            </span>
                          </div>
                          <div className="font-mono font-bold text-sm text-purple-800">
                            {ev.predicted_value !== null && ev.predicted_value !== undefined
                              ? `${ev.predicted_value} ${ev.unit}`
                              : ev.prediction_status}
                            {ev.lower_interval !== null && ev.upper_interval !== null && (
                              <span className="ml-2 text-[11px] font-normal text-slate-500">
                                (Range: {ev.lower_interval}–{ev.upper_interval}m)
                              </span>
                            )}
                          </div>
                          <div className="text-[11px] text-slate-600">{ev.prediction_explanation}</div>
                          <div className="text-[10px] font-mono text-slate-400">
                            Method: {ev.prediction_method} &bull; Conf: {ev.confidence} ({Math.round((ev.confidence_score || 0) * 100)}%) &bull; Train n={ev.training_sample_count}
                          </div>
                          {(ev.limitations || []).length > 0 && (
                            <div className="text-[10px] text-amber-700">
                              Limitations: {ev.limitations.join(' ')}
                            </div>
                          )}
                        </div>
                      ))}
                    </div>
                  </div>
                )}
              </div>
            )}
          </div>
        </div>
      )}
    </div>
  );
}
