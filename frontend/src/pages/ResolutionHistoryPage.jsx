import React, { useState, useEffect } from 'react';
import { useNavigate } from 'react-router-dom';
import {
  History,
  CheckCircle2,
  Cloud,
  AlertTriangle,
  Search,
  ExternalLink,
  Clock,
  Sparkles,
  RefreshCw,
  FileCheck,
  Bot,
  Database
} from 'lucide-react';
import { apiService, formatSalesforceUrl } from '../services/apiService';

export function ResolutionHistoryPage() {
  const navigate = useNavigate();
  const [runs, setRuns] = useState([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState(null);
  const [searchTerm, setSearchTerm] = useState('');

  const fetchRunHistory = async () => {
    try {
      setLoading(true);
      const data = await apiService.getAgentRuns();
      if (data && Array.isArray(data.runs)) {
        setRuns(data.runs);
      } else {
        setRuns([]);
      }
    } catch (err) {
      console.error("Failed to fetch resolution run history:", err);
      setError("Failed to load resolution audit history from backend");
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    fetchRunHistory();
  }, []);

  const filteredRuns = runs.filter(r => {
    const query = searchTerm.toLowerCase();
    const tid = (r.ticket_id || '').toLowerCase();
    const sfid = (r.salesforce_id || '').toLowerCase();
    const agent = (r.agent_assigned || '').toLowerCase();
    const summary = (r.summary || r.title || '').toLowerCase();
    return tid.includes(query) || sfid.includes(query) || agent.includes(query) || summary.includes(query);
  });

  const completedCount = runs.filter(r => r.status === 'completed').length;
  const verifiedSfCount = runs.filter(r => r.salesforce_id).length;

  return (
    <div className="flex flex-col w-full space-y-6 animate-in fade-in duration-200 font-sans pb-12">
      {/* Page Header */}
      <div className="flex flex-col lg:flex-row lg:items-center justify-between gap-4 bg-white p-6 rounded-2xl border border-slate-200/80 shadow-xs">
        <div className="space-y-1 min-w-0">
          <div className="flex items-center gap-3">
            <h1 className="text-2xl lg:text-3xl font-extrabold text-slate-900 tracking-tight">
              AI Resolution History &amp; Audit Ledger
            </h1>
            <span className="inline-flex items-center gap-1.5 px-2.5 py-0.5 rounded-full text-xs font-semibold bg-purple-50 text-purple-700 border border-purple-200/60">
              <History className="w-3.5 h-3.5 text-purple-600" />
              Immutable Log
            </span>
          </div>
          <p className="text-xs text-slate-500 font-normal">
            Persisted execution ledger of Jira tickets processed by Autonomous AI Agents and verified in Salesforce.
          </p>
        </div>

        <button
          onClick={fetchRunHistory}
          className="inline-flex items-center gap-1.5 px-3.5 py-2 rounded-xl bg-white border border-slate-200 hover:bg-slate-50 text-slate-700 text-xs font-semibold transition-colors shadow-xs cursor-pointer self-start lg:self-auto"
          type="button"
        >
          <RefreshCw className={`w-3.5 h-3.5 text-slate-500 ${loading ? 'animate-spin' : ''}`} />
          <span>Refresh Ledger</span>
        </button>
      </div>

      {/* Metrics Strip */}
      <div className="grid grid-cols-1 sm:grid-cols-3 gap-4">
        {/* Metric 1 */}
        <div className="bg-white p-5 rounded-2xl border border-slate-200/80 shadow-xs flex flex-col justify-between group">
          <div className="flex items-center justify-between pb-2">
            <span className="text-[11px] font-bold uppercase tracking-wider text-slate-500">Recorded Runs</span>
            <div className="w-7 h-7 rounded-lg bg-purple-50 text-purple-600 flex items-center justify-center">
              <Database className="w-4 h-4" />
            </div>
          </div>
          <div className="flex flex-col gap-1">
            <div className="text-3xl font-extrabold text-slate-900 tracking-tight font-mono">{runs.length}</div>
            <div className="pt-2 border-t border-slate-100 flex items-center justify-between text-xs">
              <span className="text-slate-500">Backend Store</span>
              <span className="text-purple-700 font-bold font-mono">In-Memory + Disk</span>
            </div>
          </div>
        </div>

        {/* Metric 2 */}
        <div className="bg-white p-5 rounded-2xl border border-slate-200/80 shadow-xs flex flex-col justify-between group">
          <div className="flex items-center justify-between pb-2">
            <span className="text-[11px] font-bold uppercase tracking-wider text-slate-500">Completed Resolutions</span>
            <div className="w-7 h-7 rounded-lg bg-emerald-50 text-emerald-600 flex items-center justify-center">
              <CheckCircle2 className="w-4 h-4" />
            </div>
          </div>
          <div className="flex flex-col gap-1">
            <div className="text-3xl font-extrabold text-slate-900 tracking-tight font-mono">{completedCount}</div>
            <div className="pt-2 border-t border-slate-100 flex items-center justify-between text-xs">
              <span className="text-slate-500">Status</span>
              <span className="text-emerald-700 font-bold font-mono">Verified Success</span>
            </div>
          </div>
        </div>

        {/* Metric 3 */}
        <div className="bg-white p-5 rounded-2xl border border-slate-200/80 shadow-xs flex flex-col justify-between group">
          <div className="flex items-center justify-between pb-2">
            <span className="text-[11px] font-bold uppercase tracking-wider text-slate-500">Verified Salesforce Records</span>
            <div className="w-7 h-7 rounded-lg bg-blue-50 text-blue-600 flex items-center justify-center">
              <Cloud className="w-4 h-4" />
            </div>
          </div>
          <div className="flex flex-col gap-1">
            <div className="text-3xl font-extrabold text-slate-900 tracking-tight font-mono">{verifiedSfCount}</div>
            <div className="pt-2 border-t border-slate-100 flex items-center justify-between text-xs">
              <span className="text-slate-500">Verification</span>
              <span className="text-blue-700 font-bold font-mono">Readback Verified</span>
            </div>
          </div>
        </div>
      </div>

      {error && (
        <div className="p-4 rounded-xl bg-rose-50 border border-rose-200 text-rose-700 text-xs font-semibold flex items-center gap-2">
          <AlertTriangle className="w-4 h-4 text-rose-600 shrink-0" />
          <span>{error}</span>
        </div>
      )}

      {/* Audit Ledger Table */}
      <div className="bg-white border border-slate-200/80 rounded-2xl shadow-xs overflow-hidden flex flex-col">
        <div className="px-5 py-4 bg-slate-50/70 border-b border-slate-100 flex flex-col sm:flex-row items-start sm:items-center justify-between gap-3">
          <div className="flex items-center gap-2">
            <History className="w-4 h-4 text-purple-600" />
            <span className="text-sm font-bold text-slate-900">Recorded Audit Runs ({filteredRuns.length})</span>
          </div>
          <div className="relative w-full sm:w-64">
            <Search className="w-3.5 h-3.5 absolute left-3 top-1/2 -translate-y-1/2 text-slate-400 pointer-events-none" />
            <input
              type="text"
              placeholder="Filter audit records..."
              value={searchTerm}
              onChange={(e) => setSearchTerm(e.target.value)}
              className="w-full pl-8 pr-3 py-1.5 text-xs rounded-xl bg-white border border-slate-200 text-slate-800 outline-none focus:ring-1 focus:ring-purple-500 font-medium"
            />
          </div>
        </div>

        {loading ? (
          <div className="p-12 text-center text-xs font-semibold text-slate-400 flex items-center justify-center gap-2">
            <RefreshCw className="w-4 h-4 animate-spin text-purple-600" />
            <span>Loading audit ledger...</span>
          </div>
        ) : filteredRuns.length === 0 ? (
          <div className="p-12 text-center text-xs font-medium text-slate-400 flex flex-col items-center gap-2">
            <Clock className="w-6 h-6 text-slate-300" />
            <span>No agent resolution runs recorded in the backend store yet.</span>
            <p className="text-[11px] text-slate-400 max-w-sm">
              Runs will automatically populate here as tickets are processed through Agent Operations or incoming Jira webhooks.
            </p>
          </div>
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full text-left border-collapse text-xs">
              <thead>
                <tr className="bg-slate-50 text-slate-500 font-bold uppercase tracking-wider border-b border-slate-100">
                  <th className="py-3 px-4">Run ID</th>
                  <th className="py-3 px-4">Ticket Key</th>
                  <th className="py-3 px-4">Agent Assigned</th>
                  <th className="py-3 px-4">Status</th>
                  <th className="py-3 px-4">Salesforce Record ID</th>
                  <th className="py-3 px-4">Executed At</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100 text-slate-800 font-medium">
                {filteredRuns.map((r, idx) => {
                  const sfUrl = formatSalesforceUrl(r.salesforce_id, r.salesforce_url);
                  return (
                    <tr 
                      key={r.run_id || idx}
                      onClick={() => navigate(`/tickets/${r.ticket_id}`)}
                      className="hover:bg-slate-50/80 transition-colors cursor-pointer"
                    >
                      <td className="py-3 px-4 font-mono font-bold text-purple-700">
                        #{String(r.run_id || `RUN-${idx + 1}`).slice(0, 10)}
                      </td>
                      <td className="py-3 px-4">
                        <span className="font-mono font-bold text-slate-900 bg-slate-100 px-2 py-0.5 rounded">
                          {r.ticket_id}
                        </span>
                      </td>
                      <td className="py-3 px-4 font-semibold text-slate-700">{r.agent_assigned || 'Autonomous Reasoner'}</td>
                      <td className="py-3 px-4">
                        <span className={`px-2.5 py-0.5 rounded-full font-bold uppercase text-[10px] inline-flex items-center gap-1 ${
                          r.status === 'completed' ? 'bg-emerald-50 text-emerald-700 border border-emerald-200' :
                          r.status === 'running' ? 'bg-purple-50 text-purple-700 border border-purple-200 animate-pulse' :
                          r.status === 'awaiting_approval' || r.status === 'paused' ? 'bg-amber-50 text-amber-700 border border-amber-200' :
                          'bg-rose-50 text-rose-700 border border-rose-200'
                        }`}>
                          <span className={`w-1.5 h-1.5 rounded-full ${
                            r.status === 'completed' ? 'bg-emerald-600' :
                            r.status === 'running' ? 'bg-purple-600' :
                            r.status === 'awaiting_approval' || r.status === 'paused' ? 'bg-amber-600' :
                            'bg-rose-600'
                          }`}></span>
                          {r.status}
                        </span>
                      </td>
                      <td className="py-3 px-4 font-mono">
                        {r.salesforce_id ? (
                          <a 
                            href={sfUrl}
                            target="_blank"
                            rel="noopener noreferrer"
                            onClick={(e) => e.stopPropagation()}
                            className="text-purple-600 hover:text-purple-800 hover:underline flex items-center gap-1 font-bold"
                          >
                            {r.salesforce_id}
                            <ExternalLink className="w-3 h-3" />
                          </a>
                        ) : (
                          <span className="text-slate-400 font-normal">—</span>
                        )}
                      </td>
                      <td className="py-3 px-4 text-slate-500 font-mono text-[11px]">
                        {r.timestamp ? new Date(r.timestamp * 1000).toLocaleString() : (r.created_at || 'Recently')}
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        )}
      </div>
    </div>
  );
}
