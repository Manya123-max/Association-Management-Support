import React, { useState, useEffect } from 'react';
import { useNavigate } from 'react-router-dom';
import { apiService, formatSalesforceUrl } from '../services/apiService';

export function ResolutionHistoryPage() {
  const navigate = useNavigate();
  const [runs, setRuns] = useState([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState(null);
  const [searchTerm, setSearchTerm] = useState('');

  useEffect(() => {
    async function fetchRunHistory() {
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
    }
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
    <div className="flex flex-col w-full space-y-6 animate-in fade-in duration-200">
      {/* Page Header */}
      <div className="flex flex-col lg:flex-row lg:items-center justify-between gap-4 bg-surface-container-lowest p-6 rounded-xl border border-outline-variant/20 shadow-xs">
        <div className="flex flex-col space-y-1 min-w-0">
          <h1 className="text-2xl lg:text-3xl font-bold text-on-surface tracking-tight">
            AI Resolution History &amp; Audit Ledger
          </h1>
          <p className="text-sm font-normal text-on-surface-variant">
            Persisted execution ledger of Jira tickets processed by Autonomous AI Agents and verified in Salesforce.
          </p>
        </div>
      </div>

      {/* Metrics Strip */}
      <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-4">
        <div className="bg-surface-container-lowest p-5 rounded-xl border border-outline-variant/20 shadow-xs flex flex-col justify-between">
          <div className="flex items-center justify-between pb-2">
            <span className="text-xs uppercase font-extrabold tracking-wider text-on-surface-variant">Recorded Runs</span>
            <span className="material-symbols-outlined text-lg text-secondary">task_alt</span>
          </div>
          <div className="flex flex-col gap-1">
            <div className="text-3xl font-extrabold text-on-surface tracking-tight font-mono">{runs.length}</div>
            <span className="text-xs text-secondary font-bold">Backend Run Store</span>
          </div>
        </div>

        <div className="bg-surface-container-lowest p-5 rounded-xl border border-outline-variant/20 shadow-xs flex flex-col justify-between">
          <div className="flex items-center justify-between pb-2">
            <span className="text-xs uppercase font-extrabold tracking-wider text-on-surface-variant">Completed Resolutions</span>
            <span className="material-symbols-outlined text-lg text-secondary">check_circle</span>
          </div>
          <div className="flex flex-col gap-1">
            <div className="text-3xl font-extrabold text-secondary tracking-tight font-mono">{completedCount}</div>
            <span className="text-xs text-secondary font-bold">Verified Success</span>
          </div>
        </div>

        <div className="bg-surface-container-lowest p-5 rounded-xl border border-outline-variant/20 shadow-xs flex flex-col justify-between">
          <div className="flex items-center justify-between pb-2">
            <span className="text-xs uppercase font-extrabold tracking-wider text-on-surface-variant">Verified Salesforce Records</span>
            <span className="material-symbols-outlined text-lg text-secondary">cloud_done</span>
          </div>
          <div className="flex flex-col gap-1">
            <div className="text-3xl font-extrabold text-secondary tracking-tight font-mono">{verifiedSfCount}</div>
            <span className="text-xs text-secondary font-bold">Readback Verified</span>
          </div>
        </div>
      </div>

      {error && (
        <div className="p-4 rounded-xl bg-error/10 border border-error/30 text-error text-sm font-bold flex items-center gap-2">
          <span className="material-symbols-outlined">error</span>
          <span>{error}</span>
        </div>
      )}

      {/* Audit Ledger Table */}
      <div className="bg-surface-container-lowest border border-outline-variant/20 rounded-xl shadow-xs overflow-hidden flex flex-col">
        <div className="px-5 py-4 bg-surface-container-low/50 border-b border-outline-variant/20 flex flex-col sm:flex-row items-start sm:items-center justify-between gap-3">
          <span className="text-sm font-bold text-on-surface">Recorded Runs ({filteredRuns.length})</span>
          <input
            type="text"
            placeholder="Filter audit records..."
            value={searchTerm}
            onChange={(e) => setSearchTerm(e.target.value)}
            className="px-3 py-1.5 text-xs rounded-lg bg-surface-container-lowest border border-outline-variant/30 text-on-surface outline-none focus:ring-1 focus:ring-secondary w-full sm:w-64 font-medium"
          />
        </div>

        {loading ? (
          <div className="p-8 text-center text-sm font-semibold text-on-surface-variant flex items-center justify-center gap-2">
            <span className="material-symbols-outlined animate-spin text-secondary">autorenew</span>
            <span>Loading run history...</span>
          </div>
        ) : filteredRuns.length === 0 ? (
          <div className="p-12 text-center text-sm font-semibold text-on-surface-variant flex flex-col items-center gap-2">
            <span className="material-symbols-outlined text-3xl text-outline-variant">history_toggle_off</span>
            <span>No agent resolution runs recorded in the backend store.</span>
          </div>
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full text-left border-collapse">
              <thead>
                <tr className="bg-surface-container-low/70 text-on-surface-variant text-xs font-bold uppercase tracking-wider border-b border-outline-variant/20">
                  <th className="py-3.5 px-4 font-bold">Run ID</th>
                  <th className="py-3.5 px-4 font-bold">Ticket Key</th>
                  <th className="py-3.5 px-4 font-bold">Agent Assigned</th>
                  <th className="py-3.5 px-4 font-bold">Status</th>
                  <th className="py-3.5 px-4 font-bold">Salesforce Record ID</th>
                  <th className="py-3.5 px-4 font-bold">Executed At</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-outline-variant/15 text-xs text-on-surface font-medium">
                {filteredRuns.map((r, idx) => {
                  const sfUrl = formatSalesforceUrl(r.salesforce_id, r.salesforce_url);
                  return (
                    <tr 
                      key={r.run_id || idx}
                      onClick={() => navigate(`/tickets/${r.ticket_id}`)}
                      className="hover:bg-surface-container-low/50 transition-colors cursor-pointer"
                    >
                      <td className="py-3 px-4 font-mono font-bold text-secondary">{r.run_id || `RUN-${idx + 1}`}</td>
                      <td className="py-3 px-4 font-bold text-on-surface">{r.ticket_id}</td>
                      <td className="py-3 px-4 font-semibold">{r.agent_assigned || 'AI Reasoner'}</td>
                      <td className="py-3 px-4">
                        <span className={`px-2 py-0.5 rounded text-[11px] font-bold ${
                          r.status === 'completed' ? 'bg-secondary/15 text-secondary' :
                          r.status === 'awaiting_approval' || r.status === 'PENDING_APPROVAL' ? 'bg-error/10 text-error' :
                          'bg-surface-container-high text-on-surface-variant'
                        }`}>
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
                            className="text-primary hover:underline font-bold"
                          >
                            {r.salesforce_id}
                          </a>
                        ) : (
                          <span className="text-on-surface-variant font-normal">None</span>
                        )}
                      </td>
                      <td className="py-3 px-4 text-on-surface-variant">{r.timestamp || r.created_at || 'Recently'}</td>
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
