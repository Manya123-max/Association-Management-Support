import React, { useState, useEffect, useRef, useMemo } from 'react';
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
  GitCompare
} from 'lucide-react';
import { apiService } from '../services/apiService';
import { formatErrorMessage } from '../utils/notificationUtils';

export function EffortBenchmarkPage() {
  const fileInputRef = useRef(null);
  const [datasets, setDatasets] = useState([]);
  const [activeDataset, setActiveDataset] = useState(null);
  const [agentBenchmark, setAgentBenchmark] = useState(null);
  const [comparison, setComparison] = useState(null);
  const [similarityAnalysis, setSimilarityAnalysis] = useState(null);
  const [loading, setLoading] = useState(false);
  const [uploading, setUploading] = useState(false);
  const [errorMessage, setErrorMessage] = useState(null);
  const [activeTab, setActiveTab] = useState('similar_matches'); // 'similar_matches', 'jira_solved', 'uploaded_human'
  const [expandedJiraIds, setExpandedJiraIds] = useState({});
  const [searchQuery, setSearchQuery] = useState('');
  const [filterMode, setFilterMode] = useState('all'); // 'all', 'with_dates'
  const [isDragging, setIsDragging] = useState(false);

  useEffect(() => {
    loadInitialData();
  }, []);

  const applyDatasetPayload = (ds) => {
    setActiveDataset(ds);
    if (ds?.agent_benchmark) setAgentBenchmark(ds.agent_benchmark);
    if (ds?.comparison) setComparison(ds.comparison);
    if (ds?.similarity_analysis) {
      setSimilarityAnalysis(ds.similarity_analysis);
      // Auto-expand the first Jira ticket that has similar matches
      const firstMatch = (ds.similarity_analysis.jira_matches || []).find((m) => m.similar_matches_count > 0);
      if (firstMatch) {
        setExpandedJiraIds({ [firstMatch.jira_ticket_id]: true });
      }
    }
  };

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
        const latest = await apiService.getEffortDataset(list[0].dataset_id, 500, 0);
        applyDatasetPayload(latest);
      }
    } catch (err) {
      console.warn('Failed to load effort benchmark data:', err);
    } finally {
      setLoading(false);
    }
  };

  const handleSelectDataset = async (datasetId) => {
    setLoading(true);
    setErrorMessage(null);
    try {
      const ds = await apiService.getEffortDataset(datasetId, 500, 0);
      applyDatasetPayload(ds);
    } catch (err) {
      setErrorMessage(formatErrorMessage(err, 'Failed to load dataset'));
    } finally {
      setLoading(false);
    }
  };

  const handleFileUpload = async (file) => {
    if (!file) return;
    setUploading(true);
    setErrorMessage(null);
    try {
      const result = await apiService.uploadHistoricalTicketsSheet(file);
      applyDatasetPayload(result);
      setActiveTab('similar_matches');
      const list = await apiService.listEffortDatasets();
      setDatasets(list || []);
    } catch (err) {
      setErrorMessage(formatErrorMessage(err, 'Failed to upload and analyze spreadsheet'));
    } finally {
      setUploading(false);
      if (fileInputRef.current) fileInputRef.current.value = '';
    }
  };

  const toggleExpandJira = (ticketId) => {
    setExpandedJiraIds((prev) => ({ ...prev, [ticketId]: !prev[ticketId] }));
  };

  const filteredSimilarMatches = useMemo(() => {
    const list = similarityAnalysis?.jira_matches || [];
    if (!searchQuery.trim()) return list;
    const q = searchQuery.toLowerCase();
    return list.filter(
      (m) =>
        (m.jira_ticket_id || '').toLowerCase().includes(q) ||
        (m.jira_summary || '').toLowerCase().includes(q) ||
        (m.similar_excel_tickets || []).some(
          (et) =>
            (et.excel_ticket_id || '').toLowerCase().includes(q) ||
            (et.excel_title || '').toLowerCase().includes(q)
        )
    );
  }, [similarityAnalysis, searchQuery]);

  const filteredHumanTickets = useMemo(() => {
    const list = activeDataset?.tickets || [];
    return list.filter((t) => {
      if (filterMode === 'with_dates' && !t.has_complete_dates) return false;
      if (searchQuery.trim()) {
        const q = searchQuery.toLowerCase();
        return (
          (t.ticket_id || '').toLowerCase().includes(q) ||
          (t.title || '').toLowerCase().includes(q) ||
          (t.category || '').toLowerCase().includes(q)
        );
      }
      return true;
    });
  }, [activeDataset, filterMode, searchQuery]);

  const filteredSolvedJiraTickets = useMemo(() => {
    const list = agentBenchmark?.solved_tickets || [];
    if (!searchQuery.trim()) return list;
    const q = searchQuery.toLowerCase();
    return list.filter(
      (t) =>
        (t.ticket_id || '').toLowerCase().includes(q) ||
        (t.summary || '').toLowerCase().includes(q) ||
        (t.specialist_agent || '').toLowerCase().includes(q)
    );
  }, [agentBenchmark, searchQuery]);

  const summary = activeDataset?.summary || {};
  const matchedSummary = similarityAnalysis?.matched_summary || {};
  const activeDelta = matchedSummary.can_compare ? matchedSummary : comparison;

  const formatDateShort = (iso) => {
    if (!iso) return '—';
    try {
      return new Date(iso).toLocaleString(undefined, {
        month: 'short',
        day: 'numeric',
        year: 'numeric',
        hour: '2-digit',
        minute: '2-digit'
      });
    } catch {
      return iso;
    }
  };

  const formatDuration = (hours, minutes) => {
    if (hours === null || hours === undefined) return 'Missing dates';
    if (hours >= 24) {
      return `${(hours / 24).toFixed(1)} days (${hours}h)`;
    }
    if (hours >= 1) {
      return `${hours} hrs (${minutes}m)`;
    }
    return `${minutes} mins`;
  };

  return (
    <div className="space-y-6 pb-12">
      {/* Header */}
      <div className="flex flex-col md:flex-row md:items-center justify-between gap-4">
        <div>
          <div className="flex items-center gap-2.5">
            <h1 className="text-2xl font-bold text-slate-900 tracking-tight">
              Human vs. Agent Effort Benchmark
            </h1>
            <span className="px-2.5 py-0.5 rounded-full text-[11px] font-semibold bg-purple-50 text-purple-700 border border-purple-200">
              Similar-Ticket Matching
            </span>
          </div>
          <p className="text-sm text-slate-500 mt-1">
            Matches actually solved Jira tickets against similar historical tickets in your uploaded Excel sheet and compares real Agent solve time against Human completion time.
          </p>
        </div>

        <div className="flex items-center gap-2.5 shrink-0">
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
            {uploading ? 'Analyzing Excel...' : 'Upload Historical Excel'}
          </button>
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

      {/* Drag & Drop Upload Zone */}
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
        onClick={() => fileInputRef.current?.click()}
        className={`cursor-pointer rounded-2xl border-2 border-dashed transition-all ${
          activeDataset ? 'p-4' : 'p-10'
        } ${
          isDragging
            ? 'border-purple-500 bg-purple-50/70'
            : 'border-slate-300 bg-white hover:border-purple-400 hover:bg-slate-50/60'
        }`}
      >
        <div className="flex flex-col sm:flex-row items-center justify-between gap-4">
          <div className="flex items-center gap-3.5">
            <div className="w-11 h-11 rounded-xl bg-purple-50 text-purple-600 border border-purple-100 flex items-center justify-center shrink-0">
              <FileSpreadsheet className="w-5 h-5" />
            </div>
            <div>
              <p className="text-sm font-semibold text-slate-800">
                {activeDataset
                  ? `Uploaded Sheet: ${activeDataset.filename} (${summary.tickets_with_dates ?? 0} of ${activeDataset.analyzed_count} rows have valid Start & Complete Dates)`
                  : 'Drop your historical tickets Excel (.xlsx, .xls) or CSV file here'}
              </p>
              <p className="text-xs text-slate-500 mt-0.5">
                Human effort is computed directly from <span className="font-mono">complete_date - start_date</span> and matched against similar solved Jira tickets.
              </p>
              {activeDataset?.detected_columns && (
                <p className="text-[11px] text-slate-400 mt-1 font-mono">
                  Mapped columns:{' '}
                  {Object.entries(activeDataset.detected_columns)
                    .map(([k, v]) => `${k}→"${v}"`)
                    .join(', ')}
                </p>
              )}
            </div>
          </div>

          {datasets.length > 1 && (
            <div onClick={(e) => e.stopPropagation()} className="flex items-center gap-2">
              <span className="text-xs text-slate-500">Dataset:</span>
              <select
                value={activeDataset?.dataset_id || ''}
                onChange={(e) => handleSelectDataset(e.target.value)}
                className="text-xs rounded-lg border border-slate-200 bg-slate-50 px-2.5 py-1.5 text-slate-700 font-medium"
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

      {/* KPI Comparison Cards */}
      <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-4">
        <div className="bg-white p-4 rounded-2xl border border-slate-200/80 shadow-xs">
          <div className="flex items-center justify-between">
            <span className="text-[11px] font-bold uppercase tracking-wider text-slate-500">Similar Jira Matches</span>
            <GitCompare className="w-4 h-4 text-purple-600" />
          </div>
          <div className="my-2 text-3xl font-bold font-mono text-slate-900">
            {similarityAnalysis ? `${matchedSummary.jira_tickets_with_matches ?? 0}/${matchedSummary.jira_tickets_analyzed ?? 0}` : '—'}
          </div>
          <div className="text-[11px] text-slate-500 pt-2 border-t border-slate-100">
            Solved Jira tickets matched to similar Excel rows
          </div>
        </div>

        <div className="bg-white p-4 rounded-2xl border border-slate-200/80 shadow-xs">
          <div className="flex items-center justify-between">
            <span className="text-[11px] font-bold uppercase tracking-wider text-slate-500">
              {matchedSummary.matched_human_avg_hours !== null && matchedSummary.matched_human_avg_hours !== undefined
                ? 'Similar Human Avg'
                : 'Overall Human Avg'}
            </span>
            <User className="w-4 h-4 text-amber-600" />
          </div>
          <div className="my-2 flex items-baseline gap-2">
            <span className="text-3xl font-bold font-mono text-slate-900">
              {matchedSummary.matched_human_avg_hours !== null && matchedSummary.matched_human_avg_hours !== undefined
                ? `${matchedSummary.matched_human_avg_hours}h`
                : summary.avg_human_hours !== null && summary.avg_human_hours !== undefined
                ? `${summary.avg_human_hours}h`
                : '—'}
            </span>
          </div>
          <div className="text-[11px] text-slate-500 pt-2 border-t border-slate-100">
            {matchedSummary.matched_human_avg_minutes !== null && matchedSummary.matched_human_avg_minutes !== undefined
              ? `${matchedSummary.matched_human_avg_minutes} mins avg on matched similar tickets`
              : summary.avg_human_minutes !== null && summary.avg_human_minutes !== undefined
              ? `${summary.avg_human_minutes} mins overall (${summary.tickets_with_dates} rows)`
              : 'Requires Start & Complete dates'}
          </div>
        </div>

        <div className="bg-white p-4 rounded-2xl border border-slate-200/80 shadow-xs">
          <div className="flex items-center justify-between">
            <span className="text-[11px] font-bold uppercase tracking-wider text-slate-500">Agent Solved (Actual Jira)</span>
            <Bot className="w-4 h-4 text-indigo-600" />
          </div>
          <div className="my-2 flex items-baseline gap-2">
            <span className="text-3xl font-bold font-mono text-slate-900">
              {matchedSummary.matched_agent_avg_seconds !== null && matchedSummary.matched_agent_avg_seconds !== undefined
                ? `${matchedSummary.matched_agent_avg_seconds}s`
                : agentBenchmark?.avg_agent_duration_seconds !== null && agentBenchmark?.avg_agent_duration_seconds !== undefined
                ? `${agentBenchmark.avg_agent_duration_seconds}s`
                : '—'}
            </span>
          </div>
          <div className="text-[11px] text-slate-500 pt-2 border-t border-slate-100">
            {agentBenchmark
              ? `${agentBenchmark.total_solved_jira_tickets} solved Jira tickets (${agentBenchmark.timed_agent_runs_count} timed)`
              : 'Loading solved Jira tickets...'}
          </div>
        </div>

        <div className="bg-white p-4 rounded-2xl border border-slate-200/80 shadow-xs">
          <div className="flex items-center justify-between">
            <span className="text-[11px] font-bold uppercase tracking-wider text-slate-500">Matched Effort Saved</span>
            <Sparkles className="w-4 h-4 text-emerald-600" />
          </div>
          <div className="my-2 flex items-baseline gap-2">
            <span className="text-3xl font-bold font-mono text-emerald-600">
              {matchedSummary.can_compare
                ? `${matchedSummary.matched_efficiency_gain_pct}%`
                : comparison?.can_compare
                ? `${comparison.efficiency_gain_pct}%`
                : '—'}
            </span>
          </div>
          <div className="text-[11px] text-slate-500 pt-2 border-t border-slate-100">
            {matchedSummary.can_compare
              ? `${matchedSummary.matched_time_saved_hours}h (${matchedSummary.matched_speedup_factor}x faster) vs. similar human tickets`
              : comparison?.can_compare
              ? `${comparison.time_saved_hours}h faster vs. overall human avg`
              : 'Needs matched human dates & timed agent runs'}
          </div>
        </div>
      </div>

      {/* Category Effort Breakdown from Uploaded Excel */}
      {summary.category_breakdown && summary.category_breakdown.length > 0 && (
        <div className="bg-white p-5 rounded-2xl border border-slate-200/80 shadow-xs">
          <div className="flex items-center justify-between mb-4">
            <div className="flex items-center gap-2">
              <BarChart3 className="w-4 h-4 text-purple-600" />
              <h2 className="text-sm font-bold text-slate-900">Human Completion Time by Category (Start &rarr; Complete)</h2>
            </div>
            <span className="text-xs text-slate-500">Top categories with complete dates</span>
          </div>
          <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
            {summary.category_breakdown.map((cat) => {
              const maxHrs = Math.max(...summary.category_breakdown.map((c) => c.avg_human_hours || 0), 1);
              const pct = Math.min(100, Math.round(((cat.avg_human_hours || 0) / maxHrs) * 100));
              return (
                <div key={cat.category} className="p-3 rounded-xl bg-slate-50/80 border border-slate-100">
                  <div className="flex items-center justify-between text-xs mb-1.5">
                    <span className="font-semibold text-slate-800 truncate pr-2">{cat.category}</span>
                    <span className="text-slate-600 font-mono shrink-0">
                      {cat.with_dates_count} tickets &bull; avg {cat.avg_human_hours}h
                    </span>
                  </div>
                  <div className="h-2 w-full rounded-full bg-slate-200 overflow-hidden">
                    <div
                      className="h-full rounded-full bg-gradient-to-r from-amber-500 to-purple-600"
                      style={{ width: `${pct}%` }}
                    />
                  </div>
                </div>
              );
            })}
          </div>
        </div>
      )}

      {/* Main Comparison & Inspection Tabs */}
      <div className="bg-white rounded-2xl border border-slate-200/80 shadow-xs overflow-hidden">
        <div className="px-4 pt-3 border-b border-slate-100 flex flex-col sm:flex-row sm:items-center justify-between gap-3">
          <div className="flex items-center gap-3 overflow-x-auto">
            <button
              onClick={() => setActiveTab('similar_matches')}
              className={`pb-3 px-2 text-xs font-semibold border-b-2 transition-colors cursor-pointer flex items-center gap-1.5 whitespace-nowrap ${
                activeTab === 'similar_matches'
                  ? 'border-purple-600 text-purple-700'
                  : 'border-transparent text-slate-500 hover:text-slate-800'
              }`}
            >
              <GitCompare className="w-3.5 h-3.5" />
              Similar-Ticket Comparison ({matchedSummary.jira_tickets_with_matches ?? 0})
            </button>

            <button
              onClick={() => setActiveTab('jira_solved')}
              className={`pb-3 px-2 text-xs font-semibold border-b-2 transition-colors cursor-pointer flex items-center gap-1.5 whitespace-nowrap ${
                activeTab === 'jira_solved'
                  ? 'border-indigo-600 text-indigo-700'
                  : 'border-transparent text-slate-500 hover:text-slate-800'
              }`}
            >
              <Bot className="w-3.5 h-3.5" />
              Actual Agent-Solved Jira Tickets ({agentBenchmark?.total_solved_jira_tickets ?? 0})
            </button>

            <button
              onClick={() => setActiveTab('uploaded_human')}
              className={`pb-3 px-2 text-xs font-semibold border-b-2 transition-colors cursor-pointer flex items-center gap-1.5 whitespace-nowrap ${
                activeTab === 'uploaded_human'
                  ? 'border-amber-600 text-amber-700'
                  : 'border-transparent text-slate-500 hover:text-slate-800'
              }`}
            >
              <User className="w-3.5 h-3.5" />
              Uploaded Historical Tickets ({activeDataset?.analyzed_count ?? 0})
            </button>
          </div>

          <div className="pb-2 flex items-center gap-2 flex-wrap">
            <div className="relative">
              <Search className="w-3.5 h-3.5 text-slate-400 absolute left-3 top-1/2 -translate-y-1/2" />
              <input
                type="text"
                value={searchQuery}
                onChange={(e) => setSearchQuery(e.target.value)}
                placeholder="Search ticket ID, summary, keywords..."
                className="pl-8 pr-3 py-1.5 text-xs rounded-lg border border-slate-200 bg-slate-50 focus:outline-hidden focus:border-purple-400 w-56"
              />
            </div>

            {activeTab === 'uploaded_human' && activeDataset && (
              <div className="flex items-center gap-1 bg-slate-100 p-1 rounded-lg">
                {[
                  { id: 'all', label: 'All Rows' },
                  { id: 'with_dates', label: 'With Dates' }
                ].map((tab) => (
                  <button
                    key={tab.id}
                    onClick={() => setFilterMode(tab.id)}
                    className={`px-2.5 py-1 rounded-md text-[11px] font-medium transition-colors cursor-pointer ${
                      filterMode === tab.id
                        ? 'bg-white text-slate-900 shadow-2xs'
                        : 'text-slate-600 hover:text-slate-900'
                    }`}
                  >
                    {tab.label}
                  </button>
                ))}
              </div>
            )}
          </div>
        </div>

        {/* Tab 1: Similar-Ticket Comparison (Jira Solved vs. Matching Excel Tickets) */}
        {activeTab === 'similar_matches' && (
          <div className="divide-y divide-slate-100">
            {!activeDataset ? (
              <div className="p-10 text-center text-xs text-slate-500">
                Upload an Excel or CSV sheet to match your solved Jira tickets against similar historical human tickets.
              </div>
            ) : filteredSimilarMatches.length === 0 ? (
              <div className="p-10 text-center text-xs text-slate-500">
                No solved Jira tickets found to compare against the uploaded sheet.
              </div>
            ) : (
              filteredSimilarMatches.map((m) => {
                const isExpanded = !!expandedJiraIds[m.jira_ticket_id];
                const hasMatches = m.similar_matches_count > 0;
                const hasAgentTiming = m.agent_duration_seconds !== null && m.agent_duration_seconds !== undefined;

                return (
                  <div key={m.jira_ticket_id} className="bg-white">
                    <div
                      onClick={() => hasMatches && toggleExpandJira(m.jira_ticket_id)}
                      className={`p-4 flex flex-col lg:flex-row lg:items-center justify-between gap-4 transition-colors ${
                        hasMatches ? 'cursor-pointer hover:bg-slate-50/70' : ''
                      }`}
                    >
                      <div className="flex items-start gap-3 min-w-0">
                        <div className="mt-0.5 text-slate-400">
                          {hasMatches ? (
                            isExpanded ? <ChevronDown className="w-4 h-4" /> : <ChevronRight className="w-4 h-4" />
                          ) : (
                            <span className="w-4 h-4 inline-block" />
                          )}
                        </div>
                        <div className="min-w-0">
                          <div className="flex items-center gap-2 flex-wrap">
                            <span className="font-mono font-bold text-indigo-700 text-xs">{m.jira_ticket_id}</span>
                            <span className="px-2 py-0.5 rounded-full bg-emerald-50 text-emerald-700 border border-emerald-200 text-[10px] font-semibold">
                              {m.jira_status}
                            </span>
                            <span className="text-[11px] text-slate-400">
                              {m.specialist_agent} ({m.tier})
                            </span>
                          </div>
                          <div className="text-xs font-semibold text-slate-900 mt-1">{m.jira_summary}</div>
                          {hasMatches ? (
                            <div className="text-[11px] text-purple-700 mt-1">
                              Matched <strong>{m.similar_matches_count}</strong> similar historical Excel ticket{m.similar_matches_count > 1 ? 's' : ''}
                              {m.similar_excel_tickets[0] && (
                                <span className="text-slate-500">
                                  {' '}— Top: <span className="font-mono">{m.similar_excel_tickets[0].excel_ticket_id}</span> ({m.similar_excel_tickets[0].similarity_pct}% match)
                                </span>
                              )}
                            </div>
                          ) : (
                            <div className="text-[11px] text-slate-400 italic mt-1">
                              No similar historical tickets found in {activeDataset.filename}
                            </div>
                          )}
                        </div>
                      </div>

                      {/* Side-by-side numeric comparison */}
                      <div className="flex items-center gap-4 shrink-0 pl-7 lg:pl-0">
                        <div className="text-right">
                          <div className="text-[10px] font-bold uppercase text-slate-400">Similar Human Avg</div>
                          <div className="font-mono font-bold text-xs text-amber-700">
                            {m.similar_human_avg_hours !== null && m.similar_human_avg_hours !== undefined
                              ? formatDuration(m.similar_human_avg_hours, m.similar_human_avg_minutes)
                              : '—'}
                          </div>
                        </div>

                        <div className="text-right">
                          <div className="text-[10px] font-bold uppercase text-slate-400">Actual Agent Time</div>
                          <div className="font-mono font-bold text-xs text-indigo-700">
                            {hasAgentTiming ? `${m.agent_duration_seconds}s` : 'Not timed'}
                          </div>
                        </div>

                        <div className="text-right min-w-[110px]">
                          <div className="text-[10px] font-bold uppercase text-slate-400">Effort Delta</div>
                          {m.efficiency_gain_pct !== null && m.efficiency_gain_pct !== undefined ? (
                            <span className="inline-flex items-center gap-1 px-2 py-0.5 rounded-full bg-emerald-50 text-emerald-700 border border-emerald-200 font-mono font-bold text-[11px]">
                              -{m.efficiency_gain_pct}% ({m.speedup_factor}x)
                            </span>
                          ) : (
                            <span className="text-[11px] text-slate-400">—</span>
                          )}
                        </div>
                      </div>
                    </div>

                    {/* Expanded list of similar Excel tickets */}
                    {isExpanded && hasMatches && (
                      <div className="px-11 pb-4 pt-1 bg-slate-50/70 border-t border-slate-100">
                        <div className="text-[11px] font-bold text-slate-500 uppercase tracking-wider mb-2">
                          Similar Historical Tickets in {activeDataset.filename}
                        </div>
                        <div className="rounded-xl border border-slate-200 bg-white overflow-hidden">
                          <table className="w-full text-left text-xs">
                            <thead className="bg-slate-50 text-slate-500 text-[10px] uppercase font-bold border-b border-slate-200/70">
                              <tr>
                                <th className="py-2 px-3">Excel Ticket</th>
                                <th className="py-2 px-3">Similarity &amp; Matched Terms</th>
                                <th className="py-2 px-3">Start &rarr; Complete</th>
                                <th className="py-2 px-3 text-right">Human Time</th>
                              </tr>
                            </thead>
                            <tbody className="divide-y divide-slate-100">
                              {m.similar_excel_tickets.map((et) => (
                                <tr key={et.excel_ticket_id}>
                                  <td className="py-2 px-3 max-w-xs">
                                    <span className="font-mono font-bold text-purple-700">{et.excel_ticket_id}</span>
                                    <div className="text-slate-800 font-medium truncate">{et.excel_title}</div>
                                  </td>
                                  <td className="py-2 px-3">
                                    <span className="px-1.5 py-0.5 rounded-full bg-purple-50 text-purple-700 border border-purple-200 font-mono font-semibold text-[10px]">
                                      {et.similarity_pct}% match
                                    </span>
                                    <div className="flex flex-wrap gap-1 mt-1">
                                      {(et.matched_terms || []).slice(0, 6).map((term, i) => (
                                        <span key={i} className="px-1.5 py-0.2 rounded-sm bg-slate-100 text-slate-600 font-mono text-[10px]">
                                          {term}
                                        </span>
                                      ))}
                                    </div>
                                  </td>
                                  <td className="py-2 px-3 text-[11px] text-slate-600 whitespace-nowrap">
                                    <div>{formatDateShort(et.start_date)}</div>
                                    <div className="text-slate-400">&rarr; {formatDateShort(et.complete_date)}</div>
                                  </td>
                                  <td className="py-2 px-3 text-right font-mono font-semibold text-amber-700 whitespace-nowrap">
                                    {et.has_complete_dates
                                      ? formatDuration(et.duration_hours, et.duration_minutes)
                                      : 'Missing dates'}
                                  </td>
                                </tr>
                              ))}
                            </tbody>
                          </table>
                        </div>
                      </div>
                    )}
                  </div>
                );
              })
            )}
          </div>
        )}

        {/* Tab 2: Actual Agent-Solved Jira Tickets */}
        {activeTab === 'jira_solved' && (
          <div className="overflow-x-auto">
            {filteredSolvedJiraTickets.length === 0 ? (
              <div className="p-10 text-center text-xs text-slate-500">
                No solved Jira tickets found in the current workspace.
              </div>
            ) : (
              <table className="w-full text-left text-xs">
                <thead className="bg-slate-50 text-slate-500 uppercase text-[10px] font-bold tracking-wider border-b border-slate-200/70">
                  <tr>
                    <th className="py-3 px-4">Jira Ticket</th>
                    <th className="py-3 px-3">Jira Status</th>
                    <th className="py-3 px-3">Specialist / Tier</th>
                    <th className="py-3 px-3">Actual Agent Duration</th>
                    <th className="py-3 px-4">Comparison vs. Overall Human Avg</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-100">
                  {filteredSolvedJiraTickets.map((t) => {
                    const hasTiming = t.agent_duration_seconds !== null && t.agent_duration_seconds !== undefined;
                    const humanAvgMin = summary.avg_human_minutes;
                    const savedPct =
                      hasTiming && humanAvgMin > 0
                        ? Math.max(0, ((humanAvgMin - t.agent_duration_minutes) / humanAvgMin) * 100).toFixed(1)
                        : null;

                    return (
                      <tr key={t.ticket_id} className="hover:bg-slate-50/70 transition-colors">
                        <td className="py-3 px-4 max-w-sm">
                          <div className="flex items-center gap-2">
                            <span className="font-mono font-bold text-indigo-700">{t.ticket_id}</span>
                            <span className="px-1.5 py-0.5 rounded-sm bg-slate-100 text-slate-600 text-[10px] font-medium">
                              {t.priority}
                            </span>
                          </div>
                          <div className="font-medium text-slate-800 truncate mt-0.5">{t.summary}</div>
                        </td>
                        <td className="py-3 px-3 whitespace-nowrap">
                          <span className="inline-flex items-center gap-1 px-2 py-0.5 rounded-full bg-emerald-50 text-emerald-700 border border-emerald-200 text-[11px] font-medium">
                            <CheckCircle2 className="w-3 h-3" />
                            {t.jira_status || t.status}
                          </span>
                        </td>
                        <td className="py-3 px-3 whitespace-nowrap text-slate-600">
                          <div className="font-medium text-slate-800">{t.specialist_agent}</div>
                          <div className="text-[11px] text-slate-400">{t.tier}</div>
                        </td>
                        <td className="py-3 px-3 whitespace-nowrap">
                          {hasTiming ? (
                            <div>
                              <span className="font-mono font-bold text-indigo-700">
                                {t.agent_duration_seconds}s
                              </span>
                              <div className="text-[11px] text-slate-400">
                                ({t.agent_duration_ms} ms recorded)
                              </div>
                            </div>
                          ) : (
                            <span className="text-slate-400 italic text-[11px]">
                              Solved in Jira (run timer not recorded)
                            </span>
                          )}
                        </td>
                        <td className="py-3 px-4 whitespace-nowrap">
                          {savedPct !== null ? (
                            <span className="inline-flex items-center gap-1 px-2.5 py-0.5 rounded-full bg-emerald-50 text-emerald-700 border border-emerald-200 font-mono font-semibold text-[11px]">
                              -{savedPct}% vs. {summary.avg_human_hours}h human avg
                            </span>
                          ) : (
                            <span className="text-slate-400 text-[11px]">
                              {activeDataset ? 'Requires timed run' : 'Upload Excel to compare'}
                            </span>
                          )}
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            )}
          </div>
        )}

        {/* Tab 3: Uploaded Historical Tickets (Human Effort) */}
        {activeTab === 'uploaded_human' && (
          <div className="overflow-x-auto">
            {!activeDataset ? (
              <div className="p-10 text-center text-xs text-slate-500">
                Upload an Excel or CSV file to inspect historical human ticket completion times.
              </div>
            ) : (
              <table className="w-full text-left text-xs">
                <thead className="bg-slate-50 text-slate-500 uppercase text-[10px] font-bold tracking-wider border-b border-slate-200/70">
                  <tr>
                    <th className="py-3 px-4">Ticket</th>
                    <th className="py-3 px-3">Category</th>
                    <th className="py-3 px-3">Start Date</th>
                    <th className="py-3 px-3">Complete Date</th>
                    <th className="py-3 px-4">Human Effort (Complete - Start)</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-100">
                  {filteredHumanTickets.slice(0, 100).map((t) => (
                    <tr key={t.ticket_id} className="hover:bg-slate-50/70 transition-colors">
                      <td className="py-3 px-4 max-w-xs">
                        <div className="flex items-center gap-2">
                          <span className="font-mono font-bold text-purple-700">{t.ticket_id}</span>
                          <span className="px-1.5 py-0.5 rounded-sm bg-slate-100 text-slate-600 text-[10px] font-medium">
                            {t.priority}
                          </span>
                        </div>
                        <div className="font-medium text-slate-800 truncate mt-0.5">{t.title}</div>
                      </td>
                      <td className="py-3 px-3 text-slate-600 max-w-[180px] truncate">{t.category}</td>
                      <td className="py-3 px-3 whitespace-nowrap text-slate-600">{formatDateShort(t.start_date)}</td>
                      <td className="py-3 px-3 whitespace-nowrap text-slate-600">{formatDateShort(t.complete_date)}</td>
                      <td className="py-3 px-4 whitespace-nowrap">
                        {t.has_complete_dates ? (
                          <span className="inline-flex items-center gap-1 font-mono font-semibold text-slate-800">
                            <Clock className="w-3.5 h-3.5 text-amber-600" />
                            {formatDuration(t.human_effort.duration_hours, t.human_effort.duration_minutes)}
                          </span>
                        ) : (
                          <span className="text-slate-400 italic">Missing Start/Complete Date</span>
                        )}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            )}
          </div>
        )}
      </div>
    </div>
  );
}
