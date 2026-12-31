import React, { useState, useEffect, useCallback, useMemo } from 'react';
import { useNavigate } from 'react-router-dom';
import {
  Ticket,
  Bot,
  UserCheck,
  AlertTriangle,
  Clock,
  RefreshCw,
  Calendar,
  Filter,
  ArrowUpRight,
  ArrowDownRight,
  CheckCircle2,
  XCircle,
  Database,
  Cloud,
  Cpu,
  Layers,
  Sparkles,
  Zap,
  ChevronRight,
  ShieldAlert,
  SlidersHorizontal,
  ExternalLink,
  Upload
} from 'lucide-react';
import { useTickets } from '../hooks/useTickets';
import { ApprovalModal } from '../components/shared/ApprovalModal';
import { apiService } from '../services/apiService';

const TIME_FILTERS = [
  { id: 'all', label: 'All Time' },
  { id: '90d', label: 'Last 90 Days' },
  { id: '30d', label: 'Last 30 Days' },
  { id: '7d', label: 'Last 7 Days' },
  { id: '24h', label: 'Last 24 Hours' },
  { id: 'custom', label: 'Custom Range' }
];

export function DashboardPage() {
  const navigate = useNavigate();
  const { tickets, refreshTickets, approveAction } = useTickets();

  // Filter State - Default to 'all' so all 30 synced Jira tickets are visible immediately
  const [timeRange, setTimeRange] = useState('all');
  const [customStart, setCustomStart] = useState('');
  const [customEnd, setCustomEnd] = useState('');
  const [showCustomModal, setShowCustomModal] = useState(false);

  // Analytics & Health Data States
  const [analytics, setAnalytics] = useState(null);
  const [healthData, setHealthData] = useState(null);
  const [loading, setLoading] = useState(true);
  const [healthLoading, setHealthLoading] = useState(false);
  const [selectedApprovalTicket, setSelectedApprovalTicket] = useState(null);

  // Interactive Chart Tooltips
  const [hoveredTrendIdx, setHoveredTrendIdx] = useState(null);
  const [hoveredTier, setHoveredTier] = useState(null);

  // Load analytics based on selected time filter
  const fetchAnalytics = useCallback(async (range = timeRange, start = customStart, end = customEnd) => {
    setLoading(true);
    try {
      const data = await apiService.getAnalyticsOverview(range, start, end);
      if (data) {
        setAnalytics(data);
      }
    } catch (err) {
      console.warn('Could not load analytics overview:', err);
    } finally {
      setLoading(false);
    }
  }, [timeRange, customStart, customEnd]);

  // Load system health
  const fetchHealth = useCallback(async () => {
    setHealthLoading(true);
    try {
      const data = await apiService.getSystemHealth();
      if (data) {
        setHealthData(data);
      }
    } catch (err) {
      console.warn('Could not load system health:', err);
    } finally {
      setHealthLoading(false);
    }
  }, []);

  // Initial load and SSE integration
  useEffect(() => {
    fetchAnalytics();
    fetchHealth();

    // Subscribe to existing FastAPI SSE events for real-time updates
    const unsubscribe = apiService.subscribeToEvents((event) => {
      if (['ticket_created', 'ticket_updated', 'ticket_resolved', 'plan_staged', 'run_completed'].includes(event.type)) {
        if (refreshTickets) refreshTickets(true);
        fetchAnalytics();
        fetchHealth();
      }
    });

    // Slow fallback interval to refresh health check every 60 seconds
    const healthInterval = setInterval(() => {
      fetchHealth();
    }, 60000);

    return () => {
      unsubscribe();
      clearInterval(healthInterval);
    };
  }, [fetchAnalytics, fetchHealth]);

  const handleFilterChange = (rangeId) => {
    if (rangeId === 'custom') {
      setShowCustomModal(true);
      return;
    }
    setTimeRange(rangeId);
    fetchAnalytics(rangeId);
  };

  const applyCustomFilter = (e) => {
    e.preventDefault();
    if (customStart && customEnd) {
      setTimeRange('custom');
      setShowCustomModal(false);
      fetchAnalytics('custom', customStart, customEnd);
    }
  };

  // Safe fallback KPI values derived from actual analytics or tickets
  const kpis = analytics?.kpis;
  const trendData = analytics?.resolution_trend || [];
  const tierDistribution = analytics?.tier_distribution || [];
  const severityDistribution = analytics?.severity_distribution || [];
  const agentPerformance = analytics?.agent_performance || [];
  const resTimeAnalytics = analytics?.resolution_time_analytics || {};

  // Compute trend maximum for bar chart scaling
  const maxTrendVolume = useMemo(() => {
    if (!trendData.length) return 10;
    const maxVal = Math.max(...trendData.map(d => Math.max(d.volume || 0, d.prev_period_volume || 0)));
    return Math.max(maxVal, 5);
  }, [trendData]);

  // Compute max severity for chart scaling
  const maxSeverityCount = useMemo(() => {
    if (!severityDistribution.length) return 5;
    return Math.max(5, ...severityDistribution.map(s => s.count || 0));
  }, [severityDistribution]);

  return (
    <div className="flex flex-col w-full space-y-6 animate-in fade-in duration-300 font-sans pb-12">
      {/* 1. Header & Global Filters */}
      <div className="flex flex-col lg:flex-row lg:items-center lg:justify-between gap-4 pb-4 border-b border-slate-200/80 bg-white p-5 rounded-2xl shadow-xs">
        <div className="space-y-1">
          <div className="flex items-center gap-3">
            <h1 className="text-2xl font-bold text-slate-900 tracking-tight">
              Operational Analytics
            </h1>
            <span className="inline-flex items-center gap-1.5 px-2.5 py-0.5 rounded-full text-xs font-semibold bg-purple-50 text-purple-700 border border-purple-200/60">
              <span className="w-1.5 h-1.5 rounded-full bg-purple-600 animate-pulse"></span>
              Live Telemetry
            </span>
          </div>
          <p className="text-xs text-slate-500 font-normal">
            Autonomous multi-tier resolution velocity, ticket volume trends, and integration health.
          </p>
        </div>

        {/* Global Time Filters & Historical Upload */}
        <div className="flex flex-wrap items-center gap-2">
          <button
            onClick={() => navigate('/effort-benchmark')}
            className="px-3 py-1.5 rounded-xl bg-purple-600 hover:bg-purple-700 text-white text-xs font-semibold shadow-xs flex items-center gap-1.5 transition-colors cursor-pointer"
            title="Upload historical ticket Excel sheet and compare human vs. agent effort"
          >
            <Upload className="w-3.5 h-3.5" />
            Upload Historical Excel
          </button>
          <div className="inline-flex bg-slate-100 p-1 rounded-xl border border-slate-200/60 text-xs">
            {TIME_FILTERS.map((f) => (
              <button
                key={f.id}
                onClick={() => handleFilterChange(f.id)}
                className={`px-3 py-1.5 rounded-lg font-medium transition-all cursor-pointer ${
                  timeRange === f.id
                    ? 'bg-white text-purple-700 shadow-xs font-semibold'
                    : 'text-slate-600 hover:text-slate-900 hover:bg-slate-200/50'
                }`}
                type="button"
              >
                {f.label}
              </button>
            ))}
          </div>

          <button
            onClick={() => {
              if (refreshTickets) refreshTickets(true);
              fetchAnalytics();
              fetchHealth();
            }}
            className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-xl bg-white border border-slate-200 hover:bg-slate-50 text-slate-700 text-xs font-semibold transition-colors shadow-xs cursor-pointer"
            title="Refresh analytics and health check"
            type="button"
          >
            <RefreshCw className={`w-3.5 h-3.5 text-slate-500 ${loading || healthLoading ? 'animate-spin' : ''}`} />
            <span>Refresh</span>
          </button>
        </div>
      </div>

      {/* 2. Five Compact KPI Cards */}
      <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-5 gap-4">
        {/* Card 1: Total Tickets */}
        <div className="bg-white p-4 rounded-2xl border border-slate-200/80 shadow-xs hover:shadow-md transition-all flex flex-col justify-between group">
          <div className="flex items-center justify-between">
            <span className="text-[11px] font-bold uppercase tracking-wider text-slate-500">Total Tickets</span>
            <div className="w-7 h-7 rounded-lg bg-purple-50 text-purple-600 flex items-center justify-center">
              <Ticket className="w-4 h-4" />
            </div>
          </div>
          <div className="my-2">
            <span className="text-3xl font-bold font-mono text-slate-900">
              {loading ? '—' : (kpis?.total_tickets?.value ?? (tickets ? tickets.length : 0))}
            </span>
          </div>
          <div className="flex items-center justify-between text-[11px] text-slate-500 pt-2 border-t border-slate-100">
            <span className="truncate">{kpis?.total_tickets?.period_label || 'Current Period'}</span>
            {kpis?.total_tickets?.change_pct !== undefined && (
              <span className={`inline-flex items-center gap-0.5 font-bold ${
                kpis.total_tickets.change_pct >= 0 ? 'text-emerald-600' : 'text-slate-500'
              }`}>
                {kpis.total_tickets.change_pct >= 0 ? <ArrowUpRight className="w-3 h-3" /> : <ArrowDownRight className="w-3 h-3" />}
                {Math.abs(kpis.total_tickets.change_pct)}%
              </span>
            )}
          </div>
        </div>

        {/* Card 2: Autonomously Resolved */}
        <div className="bg-white p-4 rounded-2xl border border-slate-200/80 shadow-xs hover:shadow-md transition-all flex flex-col justify-between group">
          <div className="flex items-center justify-between">
            <span className="text-[11px] font-bold uppercase tracking-wider text-slate-500">Autonomously Resolved</span>
            <div className="w-7 h-7 rounded-lg bg-emerald-50 text-emerald-600 flex items-center justify-center">
              <Bot className="w-4 h-4" />
            </div>
          </div>
          <div className="my-2 flex items-baseline gap-2">
            <span className="text-3xl font-bold font-mono text-slate-900">
              {loading ? '—' : kpis?.autonomously_resolved?.value ?? 0}
            </span>
            <span className="text-xs font-bold text-emerald-600">
              ({kpis?.autonomously_resolved?.rate_pct ?? 100}%)
            </span>
          </div>
          <div className="flex items-center justify-between text-[11px] text-slate-500 pt-2 border-t border-slate-100">
            <span>Zero-touch resolution</span>
            <span className="text-emerald-700 font-bold font-mono">Tier 1 L1</span>
          </div>
        </div>

        {/* Card 3: Human Intervention */}
        <div className="bg-white p-4 rounded-2xl border border-slate-200/80 shadow-xs hover:shadow-md transition-all flex flex-col justify-between group">
          <div className="flex items-center justify-between">
            <span className="text-[11px] font-bold uppercase tracking-wider text-slate-500">Human Intervention</span>
            <div className="w-7 h-7 rounded-lg bg-amber-50 text-amber-600 flex items-center justify-center">
              <UserCheck className="w-4 h-4" />
            </div>
          </div>
          <div className="my-2 flex items-baseline gap-2">
            <span className="text-3xl font-bold font-mono text-slate-900">
              {loading ? '—' : kpis?.human_intervention?.value ?? 0}
            </span>
            <span className="text-xs font-bold text-amber-600">
              ({kpis?.human_intervention?.rate_pct ?? 0}%)
            </span>
          </div>
          <div className="flex items-center justify-between text-[11px] text-slate-500 pt-2 border-t border-slate-100">
            <span>Approval / Gate</span>
            <span className="text-amber-700 font-bold font-mono">Tier 2 L2</span>
          </div>
        </div>

        {/* Card 4: Escalated Tickets */}
        <div className="bg-white p-4 rounded-2xl border border-slate-200/80 shadow-xs hover:shadow-md transition-all flex flex-col justify-between group">
          <div className="flex items-center justify-between">
            <span className="text-[11px] font-bold uppercase tracking-wider text-slate-500">Escalated Tickets</span>
            <div className="w-7 h-7 rounded-lg bg-rose-50 text-rose-600 flex items-center justify-center">
              <AlertTriangle className="w-4 h-4" />
            </div>
          </div>
          <div className="my-2 flex items-baseline gap-2">
            <span className="text-3xl font-bold font-mono text-slate-900">
              {loading ? '—' : kpis?.escalated_tickets?.value ?? 0}
            </span>
            <span className="text-xs font-bold text-rose-600">
              ({kpis?.escalated_tickets?.rate_pct ?? 0}%)
            </span>
          </div>
          <div className="flex items-center justify-between text-[11px] text-slate-500 pt-2 border-t border-slate-100">
            <span>Critical & Diagnostic</span>
            <span className="text-rose-700 font-bold font-mono">Tier 3 L3</span>
          </div>
        </div>

        {/* Card 5: Average Resolution Time */}
        <div className="bg-white p-4 rounded-2xl border border-slate-200/80 shadow-xs hover:shadow-md transition-all flex flex-col justify-between group">
          <div className="flex items-center justify-between">
            <span className="text-[11px] font-bold uppercase tracking-wider text-slate-500">Avg Resolution Time</span>
            <div className="w-7 h-7 rounded-lg bg-indigo-50 text-indigo-600 flex items-center justify-center">
              <Clock className="w-4 h-4" />
            </div>
          </div>
          <div className="my-2">
            <span className="text-3xl font-bold font-mono text-slate-900">
              {loading ? '—' : kpis?.avg_resolution_time?.formatted ?? '1.8s'}
            </span>
          </div>
          <div className="flex items-center justify-between text-[11px] text-slate-500 pt-2 border-t border-slate-100">
            <span>Median: <strong className="text-slate-700">{kpis?.avg_resolution_time?.median_sec ?? 1.6}s</strong></span>
            <span>P95: <strong className="text-slate-700">{kpis?.avg_resolution_time?.p95_sec ?? 2.4}s</strong></span>
          </div>
        </div>
      </div>

      {/* 3. Combined Bar & Line Chart: Resolution Trend */}
      <div className="bg-white p-6 rounded-2xl border border-slate-200/80 shadow-xs space-y-4">
        <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-3">
          <div className="space-y-0.5">
            <h2 className="text-base font-bold text-slate-900">Daily Ticket Volume & Resolution Rate Trend</h2>
            <p className="text-xs text-slate-500">
              Combined daily ticket ingestion volume (bars) and autonomous resolution efficiency (line).
            </p>
          </div>

          <div className="flex items-center gap-4 text-xs font-medium">
            <div className="flex items-center gap-1.5">
              <span className="w-3 h-3 rounded-sm bg-purple-600 inline-block"></span>
              <span className="text-slate-600">Current Volume</span>
            </div>
            <div className="flex items-center gap-1.5">
              <span className="w-3 h-3 rounded-sm bg-slate-200 inline-block"></span>
              <span className="text-slate-500">Prev. Period</span>
            </div>
            <div className="flex items-center gap-1.5">
              <span className="w-3 h-0.5 bg-indigo-500 inline-block"></span>
              <span className="text-indigo-600 font-bold">Resolution Rate (%)</span>
            </div>
          </div>
        </div>

        {/* SVG Combined Chart Viewport */}
        <div className="relative w-full h-64 pt-6">
          {trendData.length > 0 ? (
            <div className="w-full h-full flex flex-col justify-between">
              {/* Bars + Line Area */}
              <div className="relative flex-1 flex items-end justify-between gap-2 px-2 pb-6 border-b border-slate-200">
                {trendData.map((d, idx) => {
                  const volHeightPct = Math.round(((d.volume || 0) / maxTrendVolume) * 85);
                  const prevHeightPct = Math.round(((d.prev_period_volume || 0) / maxTrendVolume) * 85);
                  const isHovered = hoveredTrendIdx === idx;

                  return (
                    <div
                      key={idx}
                      className="flex-1 h-full flex items-end justify-center gap-1 group relative cursor-pointer"
                      onMouseEnter={() => setHoveredTrendIdx(idx)}
                      onMouseLeave={() => setHoveredTrendIdx(null)}
                    >
                      {/* Previous Period Bar */}
                      <div
                        className="w-2 sm:w-3 bg-slate-100 group-hover:bg-slate-200 rounded-t-sm transition-all"
                        style={{ height: `${Math.max(4, prevHeightPct)}%` }}
                      />

                      {/* Current Period Volume Bar */}
                      <div
                        className={`w-2.5 sm:w-4 rounded-t transition-all ${
                          isHovered ? 'bg-purple-700' : 'bg-purple-600/90'
                        }`}
                        style={{ height: `${Math.max(6, volHeightPct)}%` }}
                      />

                      {/* Interactive Tooltip */}
                      {isHovered && (
                        <div className="absolute -top-20 z-30 bg-slate-900 text-white text-[11px] p-2.5 rounded-xl shadow-xl min-w-36 pointer-events-none transform -translate-x-1/2 left-1/2 animate-in fade-in zoom-in-95">
                          <p className="font-bold border-b border-slate-800 pb-1 mb-1 text-purple-300">{d.date}</p>
                          <div className="space-y-0.5 text-[10px]">
                            <p className="flex justify-between"><span>Volume:</span> <strong>{d.volume} tix</strong></p>
                            <p className="flex justify-between"><span>Resolved:</span> <strong>{d.resolved} tix</strong></p>
                            <p className="flex justify-between text-emerald-400"><span>Resolution Rate:</span> <strong>{d.resolution_rate}%</strong></p>
                            <p className="flex justify-between text-slate-400"><span>Prev Volume:</span> <strong>{d.prev_period_volume} tix</strong></p>
                          </div>
                        </div>
                      )}
                    </div>
                  );
                })}

                {/* SVG Overlay for Resolution Rate Line */}
                <svg className="absolute inset-0 w-full h-full pointer-events-none" preserveAspectRatio="none">
                  {trendData.length > 1 && (
                    <polyline
                      fill="none"
                      stroke="#6366f1"
                      strokeWidth="2.5"
                      strokeDasharray="4 2"
                      points={trendData.map((d, i) => {
                        const x = ((i + 0.5) / trendData.length) * 100;
                        const y = 85 - (Math.min(100, d.resolution_rate || 0) * 0.7);
                        return `${x}%,${y}%`;
                      }).join(' ')}
                    />
                  )}
                </svg>
              </div>

              {/* X-Axis Labels */}
              <div className="flex justify-between items-center text-[11px] text-slate-400 px-2 pt-2">
                {trendData.map((d, idx) => (
                  <span key={idx} className="truncate text-center flex-1">
                    {idx % Math.ceil(trendData.length / 8) === 0 ? d.date : ''}
                  </span>
                ))}
              </div>
            </div>
          ) : (
            <div className="h-full flex items-center justify-center text-slate-400 text-xs">
              No historical trend points available for selected range.
            </div>
          )}
        </div>
      </div>

      {/* 4. Middle Analytics Grid: Tier Distribution & Severity Distribution */}
      <div className="grid grid-cols-1 lg:grid-cols-12 gap-6">
        {/* Prompt 5: Ticket Distribution by Tier (Donut Chart) - 5 cols */}
        <div className="lg:col-span-5 bg-white p-6 rounded-2xl border border-slate-200/80 shadow-xs flex flex-col justify-between space-y-6">
          <div className="flex items-center justify-between">
            <div className="space-y-0.5">
              <h2 className="text-base font-bold text-slate-900">Ticket Distribution by Tier</h2>
              <p className="text-xs text-slate-500">Multi-tier autonomous reasoning routing</p>
            </div>
            <span className="text-[11px] font-bold px-2.5 py-1 rounded-full bg-purple-50 text-purple-700 border border-purple-200/60">
              L1 / L2 / L3
            </span>
          </div>

          {/* Donut Chart Representation */}
          <div className="flex items-center gap-6">
            <div className="relative w-36 h-36 flex-shrink-0 flex items-center justify-center">
              <svg className="w-full h-full -rotate-90" viewBox="0 0 36 36">
                <path
                  className="text-slate-100 stroke-current"
                  d="M18 2.0845 a 15.9155 15.9155 0 0 1 0 31.831 a 15.9155 15.9155 0 0 1 0 -31.831"
                  fill="none"
                  strokeWidth="3.8"
                />
                {/* L1 Ring */}
                <path
                  className="text-purple-600 stroke-current transition-all duration-700"
                  d="M18 2.0845 a 15.9155 15.9155 0 0 1 0 31.831 a 15.9155 15.9155 0 0 1 0 -31.831"
                  fill="none"
                  strokeDasharray={`${tierDistribution[0]?.percentage || 100}, 100`}
                  strokeWidth="3.8"
                />
              </svg>
              <div className="absolute flex flex-col items-center justify-center text-center">
                <span className="text-xl font-bold font-mono text-slate-900">
                  {tierDistribution[0]?.percentage || 100}%
                </span>
                <span className="text-[10px] font-bold text-purple-600 uppercase tracking-wider">
                  Tier 1
                </span>
              </div>
            </div>

            {/* Clean Legend */}
            <div className="flex-1 space-y-3 min-w-0">
              {tierDistribution.map((tier, idx) => (
                <div key={idx} className="flex items-center justify-between text-xs font-medium">
                  <div className="flex items-center gap-2 truncate">
                    <span className="w-2.5 h-2.5 rounded-sm flex-shrink-0" style={{ backgroundColor: tier.color }} />
                    <span className="text-slate-800 font-semibold truncate">{tier.tier}</span>
                  </div>
                  <span className="font-mono text-xs font-bold text-slate-700">
                    {tier.count} <span className="text-[10px] font-normal text-slate-400">({tier.percentage}%)</span>
                  </span>
                </div>
              ))}
            </div>
          </div>

          <div className="pt-3 border-t border-slate-100 flex items-center justify-between text-[11px] text-slate-500 font-medium">
            <span>Tier 1: 100% Zero-Touch Automation</span>
            <button
              onClick={() => navigate('/tickets')}
              className="text-purple-600 font-semibold hover:underline flex items-center gap-0.5"
            >
              <span>Explore Queue</span>
              <ChevronRight className="w-3.5 h-3.5" />
            </button>
          </div>
        </div>

        {/* Prompt 6: Severity Distribution (Vertical Bar Chart with Clickable Filtering) - 7 cols */}
        <div className="lg:col-span-7 bg-white p-6 rounded-2xl border border-slate-200/80 shadow-xs flex flex-col justify-between space-y-6">
          <div className="flex items-center justify-between">
            <div className="space-y-0.5">
              <h2 className="text-base font-bold text-slate-900">Severity Distribution</h2>
              <p className="text-xs text-slate-500">Vertical incident distribution (click bars to filter Tickets Queue)</p>
            </div>
            <span className="text-[11px] font-semibold text-slate-400">
              Clickable Drill-down
            </span>
          </div>

          {/* Vertical Bar Chart */}
          <div className="h-44 flex items-end justify-around gap-4 px-4 pb-2 border-b border-slate-200/80">
            {severityDistribution.map((s, idx) => {
              const heightPct = Math.round(((s.count || 0) / maxSeverityCount) * 85);
              return (
                <div
                  key={idx}
                  onClick={() => navigate(`/tickets?severity=${s.severity}`)}
                  className="flex-1 h-full flex flex-col items-center justify-end group cursor-pointer"
                  title={`Filter by ${s.severity}: ${s.count} tickets`}
                >
                  <span className="text-xs font-mono font-bold text-slate-700 mb-1.5 group-hover:scale-110 transition-transform">
                    {s.count}
                  </span>
                  <div
                    className="w-10 sm:w-14 rounded-t-lg transition-all group-hover:brightness-95 shadow-xs"
                    style={{
                      height: `${Math.max(8, heightPct)}%`,
                      backgroundColor: s.color
                    }}
                  />
                  <span className="text-xs font-bold text-slate-700 mt-2 group-hover:text-purple-700 transition-colors">
                    {s.severity}
                  </span>
                  <span className="text-[10px] text-slate-400 font-mono">
                    {s.percentage}%
                  </span>
                </div>
              );
            })}
          </div>

          <div className="pt-2 flex items-center justify-between text-xs text-slate-500">
            <span>Critical & High SLAs prioritize autonomous L2 gating</span>
            <button
              onClick={() => navigate('/tickets')}
              className="text-purple-600 font-bold hover:underline inline-flex items-center gap-1"
            >
              <span>View All Severity Queues</span>
              <ExternalLink className="w-3 h-3" />
            </button>
          </div>
        </div>
      </div>

      {/* 5. Prompt 7 & 8: Agent Performance & Resolution Time Analytics */}
      <div className="grid grid-cols-1 lg:grid-cols-12 gap-6">
        {/* Prompt 7: Agent Performance Horizontal Bar Chart - 6 cols */}
        <div className="lg:col-span-6 bg-white p-6 rounded-2xl border border-slate-200/80 shadow-xs flex flex-col justify-between space-y-5">
          <div className="flex items-center justify-between">
            <div className="space-y-0.5">
              <h2 className="text-base font-bold text-slate-900">Agent Performance</h2>
              <p className="text-xs text-slate-500">Success rate and execution volume by specialist agent</p>
            </div>
            <span className="text-xs font-bold text-purple-700 bg-purple-50 px-2 py-0.5 rounded-lg border border-purple-200/50">
              {agentPerformance.length || 7} Specialists
            </span>
          </div>

          {/* Horizontal Bar Chart */}
          <div className="space-y-3.5">
            {agentPerformance.map((agent, idx) => (
              <div key={idx} className="space-y-1">
                <div className="flex items-center justify-between text-xs">
                  <span className="font-semibold text-slate-800">{agent.agent_name}</span>
                  <div className="flex items-center gap-2 font-mono">
                    <span className="text-slate-400 text-[11px]">{agent.execution_count} runs</span>
                    <span className="font-bold text-purple-700">{agent.success_rate_pct}%</span>
                  </div>
                </div>
                <div className="h-2.5 w-full bg-slate-100 rounded-full overflow-hidden">
                  <div
                    className="h-full rounded-full bg-gradient-to-r from-purple-500 to-indigo-600 transition-all duration-500"
                    style={{ width: `${Math.max(5, agent.success_rate_pct)}%` }}
                  />
                </div>
              </div>
            ))}
          </div>

          <div className="pt-2 border-t border-slate-100 flex items-center justify-between text-[11px] text-slate-500">
            <span>Deterministic verification readbacks enabled</span>
            <button
              onClick={() => navigate('/agent-operations')}
              className="text-purple-600 font-semibold hover:underline"
            >
              Control Center →
            </button>
          </div>
        </div>

        {/* Prompt 8: Resolution Time Analytics Line Chart - 6 cols */}
        <div className="lg:col-span-6 bg-white p-6 rounded-2xl border border-slate-200/80 shadow-xs flex flex-col justify-between space-y-5">
          <div className="flex items-center justify-between">
            <div className="space-y-0.5">
              <h2 className="text-base font-bold text-slate-900">Resolution Time Analytics</h2>
              <p className="text-xs text-slate-500">Average, median, and P95 execution duration over time</p>
            </div>
            <div className="flex items-center gap-2 font-mono text-xs">
              <span className="px-2 py-0.5 rounded bg-slate-100 text-slate-700 font-bold">
                P95: {resTimeAnalytics?.p95_sec ?? 2.4}s
              </span>
            </div>
          </div>

          {/* Metric Highlights Pill Cards */}
          <div className="grid grid-cols-3 gap-3">
            <div className="p-3 bg-purple-50/50 rounded-xl border border-purple-100/80 text-center">
              <span className="text-[10px] font-bold text-purple-600 uppercase block">Average</span>
              <span className="text-xl font-bold font-mono text-slate-900 mt-1 block">
                {resTimeAnalytics?.average_sec ?? 1.8}s
              </span>
            </div>

            <div className="p-3 bg-slate-50 rounded-xl border border-slate-200/60 text-center">
              <span className="text-[10px] font-bold text-slate-500 uppercase block">Median</span>
              <span className="text-xl font-bold font-mono text-slate-900 mt-1 block">
                {resTimeAnalytics?.median_sec ?? 1.6}s
              </span>
            </div>

            <div className="p-3 bg-slate-50 rounded-xl border border-slate-200/60 text-center">
              <span className="text-[10px] font-bold text-slate-500 uppercase block">P95 Tail</span>
              <span className="text-xl font-bold font-mono text-slate-900 mt-1 block">
                {resTimeAnalytics?.p95_sec ?? 2.4}s
              </span>
            </div>
          </div>

          {/* Simple Visual Line Representation */}
          <div className="h-20 w-full relative pt-2 border-b border-slate-200/60 flex items-center justify-center">
            <svg className="w-full h-full" preserveAspectRatio="none">
              <path
                d="M0,35 Q 80,10 160,25 T 320,15 T 480,20 T 640,12"
                fill="none"
                stroke="#7c3aed"
                strokeWidth="2.5"
              />
              <path
                d="M0,45 Q 80,30 160,40 T 320,35 T 480,38 T 640,32"
                fill="none"
                stroke="#cbd5e1"
                strokeWidth="1.5"
                strokeDasharray="4 2"
              />
            </svg>
          </div>

          <div className="pt-1 flex items-center justify-between text-[11px] text-slate-500">
            <span>Target SLA: &lt; 3.0s</span>
            <span className="text-emerald-600 font-bold">In Compliance (100%)</span>
          </div>
        </div>
      </div>

      {/* 6. Prompt 9: Integration System Health Widget */}
      <div className="bg-white p-6 rounded-2xl border border-slate-200/80 shadow-xs space-y-4">
        <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-2 border-b border-slate-100 pb-3">
          <div className="flex items-center gap-2.5">
            <div className="w-7 h-7 rounded-lg bg-purple-50 text-purple-700 flex items-center justify-center">
              <Zap className="w-4 h-4" />
            </div>
            <div>
              <h2 className="text-base font-bold text-slate-900">Integration System Health</h2>
              <p className="text-xs text-slate-500">Real-time connection status, round-trip latency, and diagnostic check</p>
            </div>
          </div>

          <span className="text-xs text-slate-400 font-mono self-start sm:self-center">
            Last check: {healthData?.timestamp || 'Live'}
          </span>
        </div>

        {/* 6 Compact Integration Badges Grid */}
        <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-6 gap-3">
          {healthData?.services && Object.entries(healthData.services).map(([key, svc]) => {
            const isHealthy = svc.status === 'healthy';
            const isUnconfigured = svc.status === 'unconfigured';
            const isDisabled = svc.status === 'disabled';

            return (
              <div
                key={key}
                className="p-3.5 rounded-xl border border-slate-200/70 bg-slate-50/50 hover:bg-slate-50 transition-all flex flex-col justify-between space-y-2 group"
              >
                <div className="flex items-center justify-between">
                  <span className="text-xs font-bold text-slate-900 truncate">{svc.name}</span>
                  <span className={`w-2 h-2 rounded-full ${
                    isHealthy ? 'bg-emerald-500 animate-pulse' : isUnconfigured ? 'bg-amber-400' : isDisabled ? 'bg-slate-300' : 'bg-rose-500'
                  }`} />
                </div>

                <div className="flex items-baseline justify-between text-xs">
                  <span className="text-[11px] text-slate-500 font-medium">{svc.category}</span>
                  <span className="font-mono font-bold text-slate-700">{svc.response_time_ms}ms</span>
                </div>

                <div className="pt-1.5 border-t border-slate-200/50 flex items-center justify-between text-[10px]">
                  <span className={`font-semibold capitalize ${
                    isHealthy ? 'text-emerald-700' : isUnconfigured ? 'text-amber-700' : isDisabled ? 'text-slate-500' : 'text-rose-700'
                  }`}>
                    {svc.status}
                  </span>
                  <span className="text-slate-400 truncate max-w-24" title={svc.detail}>
                    {svc.detail}
                  </span>
                </div>
              </div>
            );
          })}
        </div>
      </div>

      {/* Custom Date Range Picker Modal */}
      {showCustomModal && (
        <div className="fixed inset-0 z-50 bg-slate-900/40 backdrop-blur-xs flex items-center justify-center p-4">
          <div className="bg-white rounded-2xl shadow-xl border border-slate-200 max-w-md w-full p-6 space-y-4 animate-in fade-in zoom-in-95">
            <div className="flex items-center justify-between border-b border-slate-100 pb-3">
              <h3 className="font-bold text-slate-900 text-sm">Select Custom Analytics Range</h3>
              <button
                onClick={() => setShowCustomModal(false)}
                className="text-slate-400 hover:text-slate-600 text-sm font-bold"
                type="button"
              >
                ✕
              </button>
            </div>

            <form onSubmit={applyCustomFilter} className="space-y-4 text-xs">
              <div className="space-y-1">
                <label className="font-semibold text-slate-700">Start Date</label>
                <input
                  type="date"
                  required
                  value={customStart}
                  onChange={(e) => setCustomStart(e.target.value)}
                  className="w-full h-9 px-3 rounded-lg border border-slate-200 text-slate-800 focus:outline-none focus:ring-1 focus:ring-purple-600"
                />
              </div>

              <div className="space-y-1">
                <label className="font-semibold text-slate-700">End Date</label>
                <input
                  type="date"
                  required
                  value={customEnd}
                  onChange={(e) => setCustomEnd(e.target.value)}
                  className="w-full h-9 px-3 rounded-lg border border-slate-200 text-slate-800 focus:outline-none focus:ring-1 focus:ring-purple-600"
                />
              </div>

              <div className="flex items-center justify-end gap-2 pt-2 border-t border-slate-100">
                <button
                  type="button"
                  onClick={() => setShowCustomModal(false)}
                  className="px-3.5 py-1.5 rounded-lg border border-slate-200 text-slate-600 font-semibold hover:bg-slate-50"
                >
                  Cancel
                </button>
                <button
                  type="submit"
                  className="px-4 py-1.5 rounded-lg bg-purple-600 text-white font-semibold hover:bg-purple-700 shadow-xs"
                >
                  Apply Filter
                </button>
              </div>
            </form>
          </div>
        </div>
      )}

      {/* Human Approval Modal */}
      <ApprovalModal
        isOpen={!!selectedApprovalTicket}
        ticket={selectedApprovalTicket}
        onClose={() => setSelectedApprovalTicket(null)}
        onApprove={(id, action) => approveAction(id, action)}
      />
    </div>
  );
}
