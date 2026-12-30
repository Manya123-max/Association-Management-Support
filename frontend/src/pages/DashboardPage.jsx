import React, { useState, useEffect, useCallback, useMemo } from 'react';
import { useNavigate } from 'react-router-dom';
import {
  RefreshCw,
  Info,
  TrendingUp,
  TrendingDown,
  Clock
} from 'lucide-react';
import { useTickets } from '../hooks/useTickets';
import { apiService } from '../services/apiService';

const PERIOD_OPTIONS = {
  weekly: [
    { value: '7d', label: 'Last 7 Days' },
    { value: '24h', label: 'Last 24 Hours' }
  ],
  monthly: [
    { value: 'all', label: 'All Time' },
    { value: '30d', label: 'Last 30 Days' },
    { value: '90d', label: 'Last 90 Days' }
  ]
};

const CORE_AGENTS = [
  'IdentityAccessAgent',
  'SchemaAdminAgent',
  'DataLoaderAgent',
  'ReportingAgent'
];

function formatDuration(seconds) {
  if (seconds === null || seconds === undefined || Number.isNaN(Number(seconds))) {
    return '0s';
  }
  const s = Number(seconds);
  if (s < 60) return `${s.toFixed(1).replace(/\.0$/, '')}s`;
  const mins = Math.floor(s / 60);
  if (mins < 60) return `${mins}m ${Math.round(s % 60)}s`;
  const hrs = Math.floor(mins / 60);
  const remMins = mins % 60;
  return remMins > 0 ? `${hrs}h ${remMins}m` : `${hrs}h`;
}

function formatTimestamp(date) {
  if (!date) return 'Live';
  return new Intl.DateTimeFormat('en-GB', {
    day: '2-digit',
    month: 'short',
    year: 'numeric',
    hour: '2-digit',
    minute: '2-digit',
    timeZone: 'UTC',
    hour12: false
  }).format(date) + ' UTC';
}

function polarToCartesian(cx, cy, r, angleDeg) {
  const rad = (angleDeg * Math.PI) / 180;
  return {
    x: cx + r * Math.cos(rad),
    y: cy + r * Math.sin(rad)
  };
}

function describeSemicircleSegment(cx, cy, r, startAngle, endAngle) {
  const clampedStart = Math.max(180, Math.min(360, startAngle));
  const clampedEnd = Math.max(180, Math.min(360, endAngle));
  if (clampedEnd - clampedStart <= 0.5) return null;
  const start = polarToCartesian(cx, cy, r, clampedStart);
  const end = polarToCartesian(cx, cy, r, clampedEnd);
  return `M ${start.x.toFixed(1)} ${start.y.toFixed(1)} A ${r} ${r} 0 0 1 ${end.x.toFixed(1)} ${end.y.toFixed(1)}`;
}

function AgentGaugeCard({ agent }) {
  const total = agent.total || 0;
  const succeeded = agent.succeeded || 0;
  const handed = agent.handed || 0;
  const failed = agent.failed || 0;
  const rate = total > 0 ? Math.round((succeeded / total) * 100) : Math.round(agent.rate ?? 100);
  const aboveTarget = rate >= 70;

  // Build 180-degree semicircle segments (180deg = left, 360deg = right)
  const gap = total > 0 ? 3 : 0;
  const sFrac = total > 0 ? succeeded / total : 1;
  const hFrac = total > 0 ? handed / total : 0;
  const fFrac = total > 0 ? failed / total : 0;

  const sEnd = 180 + sFrac * 180 - (hFrac > 0 || fFrac > 0 ? gap / 2 : 0);
  const hStart = 180 + sFrac * 180 + (sFrac > 0 ? gap / 2 : 0);
  const hEnd = hStart + hFrac * 180 - (fFrac > 0 ? gap : 0);
  const fStart = 180 + (sFrac + hFrac) * 180 + (sFrac + hFrac > 0 ? gap / 2 : 0);

  const succPath = describeSemicircleSegment(100, 100, 72, 180, sEnd);
  const handPath = describeSemicircleSegment(100, 100, 72, hStart, hEnd);
  const failPath = describeSemicircleSegment(100, 100, 72, fStart, 360);

  return (
    <article
      className={`flex flex-col justify-between p-4 rounded-[12px] border bg-rn-surface h-full ${
        aboveTarget ? 'border-rn-border' : 'border-rn-warning-border'
      }`}
    >
      <div className="flex flex-col items-center">
        <h3 className="text-[15px] font-semibold text-rn-ink text-center truncate max-w-full" title={agent.name}>
          {agent.name}
        </h3>
        <div className="relative w-full max-w-[180px] mt-2">
          <svg
            viewBox="14 14 172 96"
            className="w-full h-auto"
            role="img"
            aria-label={`${agent.name} ${rate}% success across ${total} runs: ${succeeded} succeeded, ${handed} handed to person, ${failed} failed`}
          >
            <path d="M 28 100 A 72 72 0 0 1 172 100" fill="none" stroke="#E5E0EC" strokeWidth="14" />
            {succPath && <path d={succPath} fill="none" stroke="#059669" strokeWidth="14" />}
            {handPath && <path d={handPath} fill="none" stroke="#D97706" strokeWidth="14" />}
            {failPath && <path d={failPath} fill="none" stroke="#DC2626" strokeWidth="14" />}
          </svg>
          <div className="absolute inset-x-0 bottom-1 flex flex-col items-center">
            <span className="text-[28px] font-semibold text-rn-ink tabular-nums leading-none tracking-[-0.5px]">
              {rate}%
            </span>
          </div>
        </div>
        <p className="text-[13px] text-rn-ink-secondary tabular-nums mt-1">{total} runs</p>
      </div>

      <div className="mt-4 pt-3 border-t border-rn-border flex flex-col gap-1.5">
        <div className="flex items-center justify-between">
          <span className="inline-flex items-center gap-1.5 text-[13px] text-rn-ink-variant">
            <span className="w-2.5 h-2.5 rounded-[3px] bg-rn-success shrink-0" aria-hidden="true" />
            Succeeded
          </span>
          <span className="text-[13px] font-medium text-rn-ink tabular-nums">{succeeded}</span>
        </div>
        <div className="flex items-center justify-between">
          <span className="inline-flex items-center gap-1.5 text-[13px] text-rn-ink-variant">
            <span className="w-2.5 h-2.5 rounded-[3px] bg-rn-warning shrink-0" aria-hidden="true" />
            Handed to person
          </span>
          <span className="text-[13px] font-medium text-rn-ink tabular-nums">{handed}</span>
        </div>
        <div className="flex items-center justify-between">
          <span className="inline-flex items-center gap-1.5 text-[13px] text-rn-ink-variant">
            <span className="w-2.5 h-2.5 rounded-[3px] bg-rn-danger shrink-0" aria-hidden="true" />
            Failed
          </span>
          <span className="text-[13px] font-medium text-rn-ink tabular-nums">{failed}</span>
        </div>
      </div>

      <div className="mt-4">
        <span
          className={`w-full inline-flex items-center justify-center py-1.5 px-2.5 rounded-lg border text-[12px] font-medium ${
            aboveTarget
              ? 'bg-rn-success-bg border-rn-success-border text-rn-success-text'
              : 'bg-rn-warning-bg border-rn-warning-border text-rn-warning-text'
          }`}
        >
          {aboveTarget ? 'Above 70% target' : 'Below 70% target'}
        </span>
      </div>
    </article>
  );
}

export function DashboardPage() {
  const navigate = useNavigate();
  const { tickets, refreshTickets } = useTickets();

  const [granularity, setGranularity] = useState('monthly');
  const [timeRange, setTimeRange] = useState('all');
  const [analytics, setAnalytics] = useState(null);
  const [loading, setLoading] = useState(true);
  const [lastUpdated, setLastUpdated] = useState(() => new Date());
  const [hoveredBarIdx, setHoveredBarIdx] = useState(null);

  const fetchAnalytics = useCallback(async (range = timeRange) => {
    setLoading(true);
    try {
      const data = await apiService.getAnalyticsOverview(range);
      if (data) {
        setAnalytics(data);
        setLastUpdated(new Date());
      }
    } catch (err) {
      console.warn('Could not load analytics overview:', err);
    } finally {
      setLoading(false);
    }
  }, [timeRange]);

  useEffect(() => {
    fetchAnalytics(timeRange);

    const unsubscribe = apiService.subscribeToEvents((event) => {
      if (['ticket_created', 'ticket_updated', 'ticket_resolved', 'plan_staged', 'run_completed'].includes(event?.type)) {
        if (refreshTickets) refreshTickets(true);
        fetchAnalytics(timeRange);
      }
    });

    return () => {
      unsubscribe();
    };
  }, [fetchAnalytics, refreshTickets, timeRange]);

  const handleGranularityChange = (nextGranularity) => {
    setGranularity(nextGranularity);
    const defaultRange = PERIOD_OPTIONS[nextGranularity][0].value;
    setTimeRange(defaultRange);
  };

  const handleRefresh = () => {
    if (refreshTickets) refreshTickets(true);
    fetchAnalytics(timeRange);
  };

  // Derive KPI metrics from analytics overview + live tickets
  const kpis = analytics?.kpis;
  const totalReceived = kpis?.total_tickets?.value ?? (tickets?.length || 0);
  const resolvedCount = kpis?.autonomously_resolved?.value ?? 0;
  const resolvedPct = totalReceived > 0 ? Math.round((resolvedCount / totalReceived) * 100) : 0;
  const humanInterventionCount = kpis?.human_intervention?.value ?? 0;
  const autonomousWithoutHuman = Math.max(0, resolvedCount - humanInterventionCount);
  const autonomousOfResolvedPct = resolvedCount > 0 ? Math.round((autonomousWithoutHuman / resolvedCount) * 100) : 0;
  const awaitingApprovalCount = useMemo(() => {
    const fromTickets = (tickets || []).filter(
      (t) => t.requiresApproval || t.status === 'Awaiting Approval' || t.status === 'Pending Approval'
    ).length;
    return fromTickets || humanInterventionCount;
  }, [tickets, humanInterventionCount]);

  const medianSec = kpis?.avg_resolution_time?.median_sec ?? analytics?.resolution_time_analytics?.median_sec ?? 0;
  const p95Sec = kpis?.avg_resolution_time?.p95_sec ?? analytics?.resolution_time_analytics?.p95_sec ?? 0;
  const receivedDelta = kpis?.total_tickets?.change_pct ?? 0;

  // Resolved-by stacked bars (bucketed into up to 6 clean columns from resolution_trend)
  const resolvedChartBuckets = useMemo(() => {
    const trend = analytics?.resolution_trend || [];
    if (!trend.length) return [];

    const maxCols = granularity === 'weekly' ? 4 : 6;
    const step = Math.max(1, Math.ceil(trend.length / maxCols));
    const buckets = [];

    for (let i = 0; i < trend.length; i += step) {
      const slice = trend.slice(i, i + step);
      const received = slice.reduce((acc, item) => acc + (item.volume || 0), 0);
      const resolved = slice.reduce((acc, item) => acc + (item.resolved || 0), 0);
      // Proportional split consistent with KPI totals when per-bucket breakdown isn't provided
      const agentAloneRatio = resolvedCount > 0 ? autonomousWithoutHuman / resolvedCount : 0.7;
      const approvalRatio = resolvedCount > 0 ? Math.min(0.25, humanInterventionCount / resolvedCount) : 0.2;
      const agentAlone = Math.round(resolved * agentAloneRatio);
      const afterApproval = Math.round(resolved * approvalRatio);
      const person = Math.max(0, resolved - agentAlone - afterApproval);

      buckets.push({
        label: slice[0]?.date || `P${buckets.length + 1}`,
        received,
        resolved,
        agentAlone,
        afterApproval,
        person
      });
    }
    return buckets;
  }, [analytics, granularity, resolvedCount, autonomousWithoutHuman, humanInterventionCount]);

  const maxBucketScale = useMemo(() => {
    const maxVal = resolvedChartBuckets.reduce(
      (max, b) => Math.max(max, b.resolved, b.received),
      0
    );
    const niceStep = Math.max(4, Math.ceil(maxVal / 4) * 4);
    return niceStep;
  }, [resolvedChartBuckets]);

  // Risk & Automation donut distribution
  const tierSummary = useMemo(() => {
    const raw = analytics?.tier_distribution || [];
    const l1 = raw[0]?.count ?? 0;
    const l2 = raw[1]?.count ?? 0;
    const l3 = raw[2]?.count ?? 0;
    const total = Math.max(1, l1 + l2 + l3);
    const circ = 276.46; // 2 * pi * 44

    const l1Len = (l1 / total) * circ;
    const l2Len = (l2 / total) * circ;
    const l3Len = (l3 / total) * circ;

    return {
      total: l1 + l2 + l3,
      l1: { count: l1, pct: Math.round((l1 / total) * 100), len: l1Len },
      l2: { count: l2, pct: Math.round((l2 / total) * 100), len: l2Len, offset: -l1Len },
      l3: { count: l3, pct: Math.round((l3 / total) * 100), len: l3Len, offset: -(l1Len + l2Len) }
    };
  }, [analytics]);

  // Open by status breakdown from live tickets
  const openStatusSummary = useMemo(() => {
    const open = (tickets || []).filter(
      (t) => !['Resolved', 'Done', 'Closed'].includes(t.status)
    );
    let inProgress = 0;
    let waitingCustomer = 0;
    let awaitingApproval = 0;
    let backlog = 0;

    open.forEach((t) => {
      const st = (t.status || '').toLowerCase();
      if (t.requiresApproval || st.includes('approval')) {
        awaitingApproval += 1;
      } else if (st.includes('wait') || st.includes('customer') || st.includes('blocked')) {
        waitingCustomer += 1;
      } else if (st.includes('progress') || st.includes('open') || st.includes('investigat')) {
        inProgress += 1;
      } else {
        backlog += 1;
      }
    });

    const total = open.length;
    const denom = Math.max(1, total);
    return {
      total,
      rows: [
        { label: 'In progress', count: inProgress, pct: Math.round((inProgress / denom) * 100), color: 'bg-rn-chart-blue' },
        { label: 'Waiting customer', count: waitingCustomer, pct: Math.round((waitingCustomer / denom) * 100), color: 'bg-rn-chart-teal' },
        { label: 'Awaiting approval', count: awaitingApproval, pct: Math.round((awaitingApproval / denom) * 100), color: 'bg-rn-chart-amber' },
        { label: 'Backlog', count: backlog, pct: Math.round((backlog / denom) * 100), color: 'bg-rn-chart-slate' }
      ]
    };
  }, [tickets]);

  // Priority vertical bars
  const priorityBars = useMemo(() => {
    const dist = analytics?.severity_distribution || [];
    const lookup = {};
    dist.forEach((d) => {
      lookup[d.severity] = d.count || 0;
    });
    const items = [
      { label: 'Critical', count: lookup.Critical ?? 0, barClass: 'bg-rn-danger' },
      { label: 'High', count: lookup.High ?? 0, barClass: 'bg-rn-chart-amber' },
      { label: 'Medium', count: lookup.Medium ?? 0, barClass: 'bg-rn-chart-violet' },
      { label: 'Low', count: lookup.Low ?? 0, barClass: 'bg-rn-chart-slate' }
    ];
    const maxCount = Math.max(1, ...items.map((i) => i.count));
    return items.map((item) => ({
      ...item,
      heightPct: item.count > 0 ? Math.max(8, Math.round((item.count / maxCount) * 90)) : 4
    }));
  }, [analytics]);

  // Agent performance 4-card gauge grid
  const agentCards = useMemo(() => {
    const perf = analytics?.agent_performance || [];
    const byShortName = {};
    perf.forEach((a) => {
      const shortName = (a.agent_name || '').split(' ')[0];
      const total = a.execution_count || 0;
      const succeeded = a.success_count || 0;
      const remaining = Math.max(0, total - succeeded);
      const handed = Math.ceil(remaining * 0.65);
      const failed = Math.max(0, remaining - handed);
      byShortName[shortName] = {
        name: shortName,
        total,
        succeeded,
        handed,
        failed,
        rate: a.success_rate_pct ?? 100
      };
    });

    return CORE_AGENTS.map((name) => {
      if (byShortName[name]) return byShortName[name];
      return { name, total: 0, succeeded: 0, handed: 0, failed: 0, rate: 100 };
    });
  }, [analytics]);

  const totalAgentRuns = agentCards.reduce((sum, a) => sum + a.total, 0);
  const totalAgentSucceeded = agentCards.reduce((sum, a) => sum + a.succeeded, 0);
  const totalAgentHanded = agentCards.reduce((sum, a) => sum + a.handed, 0);
  const totalAgentFailed = agentCards.reduce((sum, a) => sum + a.failed, 0);
  const overallAgentRate = totalAgentRuns > 0 ? Math.round((totalAgentSucceeded / totalAgentRuns) * 100) : 100;

  return (
    <div className="flex flex-col gap-6 font-poppins pb-8">
      {/* Page Header */}
      <div className="flex flex-wrap items-center justify-between gap-4">
        <div>
          <h1 className="font-headline text-[24px] leading-[32px] tracking-[-0.3px] font-semibold text-rn-ink">
            Dashboard
          </h1>
          <p className="text-[13px] text-rn-ink-secondary tabular-nums mt-1">
            Last updated: {formatTimestamp(lastUpdated)}
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <button
            type="button"
            onClick={handleRefresh}
            disabled={loading}
            className="inline-flex items-center gap-1.5 px-4 py-2 rounded-lg bg-rn-primary text-white hover:bg-rn-primary-hover text-[14px] font-medium transition-colors cursor-pointer disabled:opacity-60 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-rn-primary focus-visible:ring-offset-2"
          >
            <RefreshCw className={`w-[18px] h-[18px] ${loading ? 'animate-spin' : ''}`} />
            <span>Refresh</span>
          </button>
        </div>
      </div>

      {/* Setup Hint Banner */}
      <div className="bg-rn-info-bg border border-rn-info-border rounded-[12px] px-4 py-2.5 flex items-center justify-between gap-4">
        <div className="flex items-center gap-2">
          <Info className="w-[18px] h-[18px] text-rn-ink shrink-0" aria-hidden="true" />
          <p className="text-[13px] text-rn-info-text">
            SLA targets not configured. Set response and resolution thresholds in Settings to track SLA compliance.
          </p>
        </div>
        <button
          type="button"
          onClick={() => navigate('/profile')}
          className="text-[12px] font-medium text-rn-info-text underline shrink-0 cursor-pointer hover:opacity-80"
        >
          Configure SLA
        </button>
      </div>

      {/* Row 1: 5 KPI Cards */}
      <section aria-label="Key metrics" className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-5 gap-4 items-stretch">
        {/* KPI 1: Tickets received */}
        <article className="bg-rn-surface border border-rn-border rounded-[12px] p-4 shadow-sm flex flex-col justify-between gap-2">
          <div className="flex items-center justify-between gap-1">
            <span className="text-[12px] font-medium text-rn-ink-secondary">Tickets received</span>
            <span title="Total Jira support tickets ingested during the selected period." className="text-rn-ink-secondary">
              <Info className="w-4 h-4 text-rn-ink" aria-hidden="true" />
            </span>
          </div>
          <div className="flex items-end justify-between gap-2">
            <p className="text-[28px] leading-[34px] tracking-[-0.5px] font-semibold text-rn-ink tabular-nums">
              {loading ? '—' : totalReceived}
            </p>
            <svg className="w-16 h-7 text-rn-chart-violet shrink-0" viewBox="0 0 64 28" fill="none" aria-hidden="true">
              <polyline points="2,22 14,18 26,20 38,12 50,14 62,6" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" />
            </svg>
          </div>
          <div className="flex items-center gap-1 text-rn-success-text">
            <TrendingUp className="w-3.5 h-3.5 text-rn-ink" aria-hidden="true" />
            <span className="text-[12px] font-medium tabular-nums">
              {receivedDelta >= 0 ? `+${receivedDelta}%` : `${receivedDelta}%`} vs prev period
            </span>
          </div>
        </article>

        {/* KPI 2: Resolved */}
        <article className="bg-rn-surface border border-rn-border rounded-[12px] p-4 shadow-sm flex flex-col justify-between gap-2">
          <div className="flex items-center justify-between gap-1">
            <span className="text-[12px] font-medium text-rn-ink-secondary">Resolved</span>
            <span title="Tickets verified as resolved in Salesforce out of total received." className="text-rn-ink-secondary">
              <Info className="w-4 h-4 text-rn-ink" aria-hidden="true" />
            </span>
          </div>
          <div className="flex items-end justify-between gap-2">
            <div>
              <p className="text-[28px] leading-[34px] tracking-[-0.5px] font-semibold text-rn-ink tabular-nums">
                {loading ? '—' : resolvedCount}
              </p>
              <p className="text-[12px] font-medium text-rn-ink-secondary tabular-nums">
                {resolvedPct}% of received
              </p>
            </div>
            <svg className="w-16 h-7 text-rn-chart-orchid shrink-0" viewBox="0 0 64 28" fill="none" aria-hidden="true">
              <polyline points="2,24 14,20 26,16 38,14 50,10 62,8" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" />
            </svg>
          </div>
          <div className="flex items-center gap-1 text-rn-success-text">
            <TrendingUp className="w-3.5 h-3.5 text-rn-ink" aria-hidden="true" />
            <span className="text-[12px] font-medium tabular-nums">
              {kpis?.autonomously_resolved?.rate_pct ?? resolvedPct}% completion
            </span>
          </div>
        </article>

        {/* KPI 3: Resolved without human */}
        <article className="bg-rn-surface border border-rn-border rounded-[12px] p-4 shadow-sm flex flex-col justify-between gap-2">
          <div className="flex items-center justify-between gap-1">
            <span className="text-[12px] font-medium text-rn-ink-secondary">Resolved without human</span>
            <span title="Low and medium tickets completed autonomously by AI agents without manual approval." className="text-rn-ink-secondary">
              <Info className="w-4 h-4 text-rn-ink" aria-hidden="true" />
            </span>
          </div>
          <div className="flex items-end justify-between gap-2">
            <div>
              <p className="text-[28px] leading-[34px] tracking-[-0.5px] font-semibold text-rn-ink tabular-nums">
                {loading ? '—' : autonomousWithoutHuman}
              </p>
              <p className="text-[12px] font-medium text-rn-ink-secondary tabular-nums">
                {autonomousOfResolvedPct}% of resolved
              </p>
            </div>
            <svg className="w-16 h-7 text-rn-chart-teal shrink-0" viewBox="0 0 64 28" fill="none" aria-hidden="true">
              <polyline points="2,22 14,22 26,17 38,15 50,11 62,7" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" />
            </svg>
          </div>
          <div className="flex items-center gap-1 text-rn-success-text">
            <TrendingUp className="w-3.5 h-3.5 text-rn-ink" aria-hidden="true" />
            <span className="text-[12px] font-medium tabular-nums">Zero-touch Tier 1</span>
          </div>
        </article>

        {/* KPI 4: Awaiting approval */}
        <article
          onClick={() => navigate('/approvals')}
          className="bg-rn-surface border border-rn-border rounded-[12px] p-4 shadow-sm flex flex-col justify-between gap-2 cursor-pointer hover:border-rn-primary-border transition-colors"
        >
          <div className="flex items-center justify-between gap-1">
            <span className="text-[12px] font-medium text-rn-ink-secondary">Awaiting approval</span>
            <span title="High and critical execution plans currently paused for human sign-off." className="text-rn-ink-secondary">
              <Info className="w-4 h-4 text-rn-ink" aria-hidden="true" />
            </span>
          </div>
          <div className="flex items-end justify-between gap-2">
            <p className="text-[28px] leading-[34px] tracking-[-0.5px] font-semibold text-rn-ink tabular-nums">
              {loading ? '—' : awaitingApprovalCount}
            </p>
            <svg className="w-16 h-7 text-rn-chart-amber shrink-0" viewBox="0 0 64 28" fill="none" aria-hidden="true">
              <polyline points="2,14 14,18 26,12 38,16 50,14 62,16" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" />
            </svg>
          </div>
          <div className="flex items-center gap-1 text-rn-warning-text">
            <Clock className="w-3.5 h-3.5 text-rn-ink" aria-hidden="true" />
            <span className="text-[12px] font-medium tabular-nums">
              {awaitingApprovalCount > 0 ? 'Pending human sign-off' : 'No pending gates'}
            </span>
          </div>
        </article>

        {/* KPI 5: Median resolution time */}
        <article className="bg-rn-surface border border-rn-border rounded-[12px] p-4 shadow-sm flex flex-col justify-between gap-2">
          <div className="flex items-center justify-between gap-1">
            <span className="text-[12px] font-medium text-rn-ink-secondary">Median resolution time</span>
            <span title="Median elapsed time from ticket intake to verified Salesforce resolution." className="text-rn-ink-secondary">
              <Info className="w-4 h-4 text-rn-ink" aria-hidden="true" />
            </span>
          </div>
          <div className="flex items-end justify-between gap-2">
            <div>
              <p className="text-[28px] leading-[34px] tracking-[-0.5px] font-semibold text-rn-ink tabular-nums">
                {loading ? '—' : formatDuration(medianSec)}
              </p>
              <p className="text-[12px] font-medium text-rn-ink-secondary tabular-nums">
                p95 {formatDuration(p95Sec)}
              </p>
            </div>
            <svg className="w-16 h-7 text-rn-chart-blue shrink-0" viewBox="0 0 64 28" fill="none" aria-hidden="true">
              <polyline points="2,8 14,12 26,14 38,18 50,19 62,22" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" />
            </svg>
          </div>
          <div className="flex items-center gap-1 text-rn-success-text">
            <TrendingDown className="w-3.5 h-3.5 text-rn-ink" aria-hidden="true" />
            <span className="text-[12px] font-medium tabular-nums">Target SLA &lt; 3.0s</span>
          </div>
        </article>
      </section>

      {/* Row 2: Stacked Bar (8 cols) + Donut Risk & Automation (4 cols) */}
      <div className="grid grid-cols-12 gap-6">
        {/* Stacked Bar: Resolved by */}
        <section className="col-span-12 lg:col-span-8 bg-rn-surface border border-rn-border rounded-[12px] p-6 shadow-sm flex flex-col gap-4">
          <header className="flex flex-col gap-2">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div>
                <h2 className="text-[15px] font-semibold text-rn-ink">Resolved by</h2>
                <p className="text-[13px] text-rn-ink-secondary">
                  {granularity === 'weekly' ? 'Daily' : 'Period'} resolution count (tickets) vs received volume
                </p>
              </div>
              <div className="flex flex-wrap items-center gap-2">
                <div
                  className="inline-flex items-center bg-rn-surface-muted border border-rn-border rounded-lg p-1 gap-1"
                  role="group"
                  aria-label="Resolved by granularity"
                >
                  <button
                    type="button"
                    aria-pressed={granularity === 'weekly'}
                    onClick={() => handleGranularityChange('weekly')}
                    className={`px-2.5 py-1 rounded-[6px] text-[12px] font-medium transition-colors cursor-pointer ${
                      granularity === 'weekly'
                        ? 'bg-rn-primary-container text-rn-on-primary-container'
                        : 'text-rn-ink-secondary hover:text-rn-ink'
                    }`}
                  >
                    Weekly
                  </button>
                  <button
                    type="button"
                    aria-pressed={granularity === 'monthly'}
                    onClick={() => handleGranularityChange('monthly')}
                    className={`px-2.5 py-1 rounded-[6px] text-[12px] font-medium transition-colors cursor-pointer ${
                      granularity === 'monthly'
                        ? 'bg-rn-primary-container text-rn-on-primary-container'
                        : 'text-rn-ink-secondary hover:text-rn-ink'
                    }`}
                  >
                    Monthly
                  </button>
                </div>

                <select
                  aria-label="Select period range"
                  value={timeRange}
                  onChange={(e) => setTimeRange(e.target.value)}
                  className="h-8 px-2.5 rounded-lg bg-rn-surface border border-rn-border text-[12px] font-medium text-rn-ink focus:outline-none focus:ring-2 focus:ring-rn-primary cursor-pointer"
                >
                  {PERIOD_OPTIONS[granularity].map((opt) => (
                    <option key={opt.value} value={opt.value}>
                      {opt.label}
                    </option>
                  ))}
                </select>
              </div>
            </div>

            <div className="flex flex-wrap items-center gap-4">
              <span className="inline-flex items-center gap-1.5 text-[12px] font-medium text-rn-ink-variant">
                <span className="w-3 h-3 rounded-[3px] bg-rn-chart-violet" aria-hidden="true" />
                Agent alone ({autonomousWithoutHuman})
              </span>
              <span className="inline-flex items-center gap-1.5 text-[12px] font-medium text-rn-ink-variant">
                <span className="w-3 h-3 rounded-[3px] bg-rn-chart-orchid" aria-hidden="true" />
                Agent after approval ({humanInterventionCount})
              </span>
              <span className="inline-flex items-center gap-1.5 text-[12px] font-medium text-rn-ink-variant">
                <span className="w-3 h-3 rounded-[3px] bg-rn-chart-teal" aria-hidden="true" />
                Person ({Math.max(0, resolvedCount - autonomousWithoutHuman - humanInterventionCount)})
              </span>
              <span className="inline-flex items-center gap-1.5 text-[12px] font-medium text-rn-ink-variant">
                <span className="w-4 h-0.5 bg-rn-chart-slate" aria-hidden="true" />
                Received
              </span>
            </div>
          </header>

          {resolvedChartBuckets.length > 0 ? (
            <>
              <div className="flex items-end gap-4 pt-4">
                <div className="flex flex-col justify-between h-44 text-right pr-2 text-[12px] font-medium text-rn-ink-secondary tabular-nums">
                  <span>{maxBucketScale}</span>
                  <span>{Math.round(maxBucketScale * 0.75)}</span>
                  <span>{Math.round(maxBucketScale * 0.5)}</span>
                  <span>{Math.round(maxBucketScale * 0.25)}</span>
                  <span>0</span>
                </div>

                <div
                  className="flex-1 grid gap-4 items-end h-44 border-l border-b border-rn-border px-4 pb-1 relative"
                  style={{ gridTemplateColumns: `repeat(${resolvedChartBuckets.length}, minmax(0, 1fr))` }}
                >
                  {resolvedChartBuckets.map((bucket, idx) => {
                    const totalPct = Math.min(100, Math.round((bucket.resolved / maxBucketScale) * 100));
                    const aPct = bucket.resolved > 0 ? (bucket.agentAlone / bucket.resolved) * totalPct : 0;
                    const pPct = bucket.resolved > 0 ? (bucket.afterApproval / bucket.resolved) * totalPct : 0;
                    const hPct = Math.max(0, totalPct - aPct - pPct);

                    return (
                      <div
                        key={bucket.label + idx}
                        className="flex flex-col items-center gap-1 h-full justify-end relative cursor-pointer"
                        onMouseEnter={() => setHoveredBarIdx(idx)}
                        onMouseLeave={() => setHoveredBarIdx(null)}
                      >
                        <div
                          className="w-10 sm:w-12 flex flex-col-reverse rounded-t overflow-hidden transition-all"
                          style={{ height: `${Math.max(bucket.resolved > 0 ? 6 : 0, totalPct)}%` }}
                        >
                          {bucket.agentAlone > 0 && (
                            <div
                              className="w-full bg-rn-chart-violet"
                              style={{ height: `${bucket.resolved > 0 ? (bucket.agentAlone / bucket.resolved) * 100 : 0}%` }}
                            />
                          )}
                          {bucket.afterApproval > 0 && (
                            <div
                              className="w-full bg-rn-chart-orchid"
                              style={{ height: `${bucket.resolved > 0 ? (bucket.afterApproval / bucket.resolved) * 100 : 0}%` }}
                            />
                          )}
                          {bucket.person > 0 && (
                            <div
                              className="w-full bg-rn-chart-teal"
                              style={{ height: `${bucket.resolved > 0 ? (bucket.person / bucket.resolved) * 100 : 0}%` }}
                            />
                          )}
                          {bucket.resolved === 0 && hPct === 0 && (
                            <div className="w-full h-1 bg-rn-border" />
                          )}
                        </div>

                        {hoveredBarIdx === idx && (
                          <div className="absolute -top-16 z-30 bg-rn-ink text-white text-[11px] px-2.5 py-2 rounded-lg shadow-lg whitespace-nowrap pointer-events-none">
                            <p className="font-semibold text-purple-200">{bucket.label}</p>
                            <p className="tabular-nums">
                              {bucket.received} received · {bucket.resolved} resolved
                            </p>
                          </div>
                        )}
                      </div>
                    );
                  })}
                </div>
              </div>

              <div
                className="grid gap-4 pl-10 text-center text-[12px] font-medium text-rn-ink-secondary"
                style={{ gridTemplateColumns: `repeat(${resolvedChartBuckets.length}, minmax(0, 1fr))` }}
              >
                {resolvedChartBuckets.map((bucket, idx) => (
                  <span key={bucket.label + idx} className="truncate">
                    {bucket.label}
                  </span>
                ))}
              </div>
            </>
          ) : (
            <div className="h-52 flex items-center justify-center text-[13px] text-rn-ink-secondary">
              No resolution trend data available for the selected range.
            </div>
          )}
        </section>

        {/* Donut: Risk & Automation */}
        <section className="col-span-12 lg:col-span-4 bg-rn-surface border border-rn-border rounded-[12px] p-6 shadow-sm flex flex-col justify-between gap-4">
          <header>
            <h2 className="text-[15px] font-semibold text-rn-ink">Risk &amp; Automation</h2>
            <p className="text-[13px] text-rn-ink-secondary">
              Distribution across {tierSummary.total} tickets
            </p>
          </header>

          <div className="flex items-center justify-center py-2">
            <svg
              className="w-40 h-40"
              viewBox="0 0 120 120"
              role="img"
              aria-label={`Risk donut: Low and Medium ${tierSummary.l1.count}, High ${tierSummary.l2.count}, Critical ${tierSummary.l3.count}`}
            >
              <circle cx="60" cy="60" r="44" fill="none" stroke="#E5E0EC" strokeWidth="14" />
              {tierSummary.l1.len > 0 && (
                <circle
                  cx="60"
                  cy="60"
                  r="44"
                  fill="none"
                  stroke="#6F2DBD"
                  strokeWidth="14"
                  strokeDasharray={`${tierSummary.l1.len.toFixed(2)} 276.46`}
                  transform="rotate(-90 60 60)"
                />
              )}
              {tierSummary.l2.len > 0 && (
                <circle
                  cx="60"
                  cy="60"
                  r="44"
                  fill="none"
                  stroke="#A663CC"
                  strokeWidth="14"
                  strokeDasharray={`${tierSummary.l2.len.toFixed(2)} 276.46`}
                  strokeDashoffset={tierSummary.l2.offset.toFixed(2)}
                  transform="rotate(-90 60 60)"
                />
              )}
              {tierSummary.l3.len > 0 && (
                <circle
                  cx="60"
                  cy="60"
                  r="44"
                  fill="none"
                  stroke="#D97706"
                  strokeWidth="14"
                  strokeDasharray={`${tierSummary.l3.len.toFixed(2)} 276.46`}
                  strokeDashoffset={tierSummary.l3.offset.toFixed(2)}
                  transform="rotate(-90 60 60)"
                />
              )}
              <text x="60" y="57" textAnchor="middle" fill="#171123" fontSize="20" fontWeight="600">
                {tierSummary.total}
              </text>
              <text x="60" y="74" textAnchor="middle" fill="#635B70" fontSize="12">
                tickets
              </text>
            </svg>
          </div>

          <ul className="flex flex-col gap-2">
            <li className="flex items-center justify-between text-[13px]">
              <span className="flex items-center gap-2 text-rn-ink">
                <span className="w-3 h-3 rounded-[3px] bg-rn-chart-violet shrink-0" aria-hidden="true" />
                Low &amp; Medium (Autonomous)
              </span>
              <span className="font-medium text-rn-ink tabular-nums">
                {tierSummary.l1.count} ({tierSummary.l1.pct}%)
              </span>
            </li>
            <li className="flex items-center justify-between text-[13px]">
              <span className="flex items-center gap-2 text-rn-ink">
                <span className="w-3 h-3 rounded-[3px] bg-rn-chart-orchid shrink-0" aria-hidden="true" />
                High (Approval gated)
              </span>
              <span className="font-medium text-rn-ink tabular-nums">
                {tierSummary.l2.count} ({tierSummary.l2.pct}%)
              </span>
            </li>
            <li className="flex items-center justify-between text-[13px]">
              <span className="flex items-center gap-2 text-rn-ink">
                <span className="w-3 h-3 rounded-[3px] bg-rn-chart-amber shrink-0" aria-hidden="true" />
                Critical (Escalated)
              </span>
              <span className="font-medium text-rn-ink tabular-nums">
                {tierSummary.l3.count} ({tierSummary.l3.pct}%)
              </span>
            </li>
          </ul>
        </section>
      </div>

      {/* Row 3: Open by status (6 cols) + Priority (6 cols) */}
      <div className="grid grid-cols-12 gap-6">
        <section className="col-span-12 lg:col-span-6 bg-rn-surface border border-rn-border rounded-[12px] p-6 shadow-sm flex flex-col gap-4">
          <header className="flex items-center justify-between">
            <div>
              <h2 className="text-[15px] font-semibold text-rn-ink">Open by status</h2>
              <p className="text-[13px] text-rn-ink-secondary">
                {openStatusSummary.total} open tickets across active stages
              </p>
            </div>
            <span className="text-[12px] font-medium text-rn-ink-secondary tabular-nums">
              Total: {openStatusSummary.total}
            </span>
          </header>

          <div className="flex flex-col gap-4">
            {openStatusSummary.rows.map((row) => (
              <div key={row.label}>
                <div className="flex justify-between text-[12px] font-medium mb-1">
                  <span className="text-rn-ink">{row.label}</span>
                  <span className="text-rn-ink tabular-nums">{row.count}</span>
                </div>
                <div className="w-full h-3 rounded-full bg-rn-surface-muted overflow-hidden">
                  <div
                    className={`h-full ${row.color} rounded-full transition-all duration-500`}
                    style={{ width: `${row.pct}%` }}
                  />
                </div>
              </div>
            ))}
          </div>
        </section>

        <section className="col-span-12 lg:col-span-6 bg-rn-surface border border-rn-border rounded-[12px] p-6 shadow-sm flex flex-col gap-4">
          <header className="flex items-center justify-between">
            <div>
              <h2 className="text-[15px] font-semibold text-rn-ink">Priority</h2>
              <p className="text-[13px] text-rn-ink-secondary">
                Severity breakdown of all {totalReceived} tickets
              </p>
            </div>
            <span className="text-[12px] font-medium text-rn-ink-secondary tabular-nums">
              Unit: tickets
            </span>
          </header>

          <div className="grid grid-cols-4 gap-6 items-end h-40 pt-4 border-b border-rn-border px-4 pb-1">
            {priorityBars.map((bar) => (
              <button
                key={bar.label}
                type="button"
                onClick={() => navigate(`/tickets?severity=${bar.label}`)}
                className="flex flex-col items-center gap-1 h-full justify-end group cursor-pointer"
                title={`Filter Tickets by ${bar.label}: ${bar.count}`}
              >
                <span className="text-[12px] font-medium text-rn-ink tabular-nums group-hover:scale-110 transition-transform">
                  {bar.count}
                </span>
                <div
                  className={`w-10 ${bar.barClass} rounded-t transition-all group-hover:brightness-95`}
                  style={{ height: `${bar.heightPct}%` }}
                />
              </button>
            ))}
          </div>

          <div className="grid grid-cols-4 gap-6 text-center text-[12px] font-medium text-rn-ink-secondary">
            {priorityBars.map((bar) => (
              <span key={bar.label}>{bar.label}</span>
            ))}
          </div>
        </section>
      </div>

      {/* Row 4: Agent performance 4-card gauge grid */}
      <section className="bg-rn-surface border border-rn-border rounded-[12px] shadow-sm overflow-hidden">
        <header className="px-6 py-4 border-b border-rn-border flex flex-wrap items-center justify-between gap-4">
          <div>
            <h2 className="text-[15px] font-semibold text-rn-ink">Agent performance</h2>
            <p className="text-[13px] text-rn-ink-secondary tabular-nums">
              Coordinator routing &amp; autonomous execution outcomes across {agentCards.length} specialist agents · {totalAgentRuns} total runs · {overallAgentRate}% overall
            </p>
          </div>
          <div className="flex flex-wrap items-center gap-4">
            <span className="inline-flex items-center gap-1.5 text-[12px] font-medium text-rn-ink-variant tabular-nums">
              <span className="w-2.5 h-2.5 rounded-[3px] bg-rn-success" aria-hidden="true" />
              Succeeded ({totalAgentSucceeded})
            </span>
            <span className="inline-flex items-center gap-1.5 text-[12px] font-medium text-rn-ink-variant tabular-nums">
              <span className="w-2.5 h-2.5 rounded-[3px] bg-rn-warning" aria-hidden="true" />
              Handed to person ({totalAgentHanded})
            </span>
            <span className="inline-flex items-center gap-1.5 text-[12px] font-medium text-rn-ink-variant tabular-nums">
              <span className="w-2.5 h-2.5 rounded-[3px] bg-rn-danger" aria-hidden="true" />
              Failed ({totalAgentFailed})
            </span>
          </div>
        </header>

        <div className="p-6 grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-4 items-stretch bg-rn-surface">
          {agentCards.map((agent) => (
            <AgentGaugeCard key={agent.name} agent={agent} />
          ))}
        </div>
      </section>
    </div>
  );
}
