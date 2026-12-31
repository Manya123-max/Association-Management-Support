import React from 'react';
import { GitBranch, Search, Code } from 'lucide-react';

export function RepositoryRegistrySection({
  filteredRepositories,
  searchQuery,
  onSearchChange,
  activeFilter,
  onFilterChange,
  onToggleRepoStatus,
}) {
  return (
    <div id="repositories-table" className="bg-white rounded-xl border border-slate-200 shadow-xs overflow-hidden scroll-mt-6">
      <div className="p-5 border-b border-slate-200 flex flex-col sm:flex-row sm:items-center sm:justify-between gap-4">
        <div>
          <h2 className="text-sm font-bold text-slate-800 flex items-center gap-2">
            <GitBranch className="w-4 h-4 text-purple-600" />
            Authorized Repositories Registry ({filteredRepositories.length})
          </h2>
          <p className="text-xs text-slate-500 mt-0.5">
            Stable GitHub repository identities and active status governance.
          </p>
        </div>

        <div className="flex items-center gap-3">
          <div className="relative">
            <Search className="w-3.5 h-3.5 text-slate-400 absolute left-3 top-1/2 -translate-y-1/2" />
            <input
              type="text"
              placeholder="Search repositories or language..."
              value={searchQuery}
              onChange={(e) => onSearchChange(e.target.value)}
              className="pl-8 pr-3 py-1.5 text-xs bg-slate-50 border border-slate-200 rounded-lg focus:outline-none focus:ring-1 focus:ring-purple-500 w-56"
            />
          </div>

          <div className="flex items-center border border-slate-200 rounded-lg overflow-hidden bg-slate-50 text-xs font-medium">
            {['all', 'active', 'inactive'].map((filter) => (
              <button
                key={filter}
                onClick={() => onFilterChange(filter)}
                className={`px-2.5 py-1.5 capitalize ${activeFilter === filter ? 'bg-white text-purple-700 font-bold shadow-xs' : 'text-slate-600'}`}
              >
                {filter}
              </button>
            ))}
          </div>
        </div>
      </div>

      <div className="overflow-x-auto">
        <table className="w-full text-left border-collapse">
          <thead>
            <tr className="bg-slate-50/70 border-b border-slate-200 text-[11px] font-bold text-slate-500 uppercase tracking-wider">
              <th className="py-3 px-4">Repository</th>
              <th className="py-3 px-4">GitHub ID</th>
              <th className="py-3 px-4">Visibility</th>
              <th className="py-3 px-4">Language</th>
              <th className="py-3 px-4">Default Branch</th>
              <th className="py-3 px-4">Last Synced</th>
              <th className="py-3 px-4 text-center">Status</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-slate-100 text-xs">
            {filteredRepositories.length === 0 ? (
              <tr>
                <td colSpan="7" className="text-center py-8 text-slate-400">
                  No repositories found matching your filter criteria.
                </td>
              </tr>
            ) : (
              filteredRepositories.map((repo) => (
                <tr key={repo.id} className="hover:bg-slate-50/60 transition">
                  <td className="py-3 px-4">
                    <div className="font-semibold text-slate-800 flex items-center gap-1.5">
                      <Code className="w-3.5 h-3.5 text-purple-600 shrink-0" />
                      <span>{repo.full_name}</span>
                    </div>
                    <span className="text-[10px] text-slate-400">Owner: {repo.owner || '—'}</span>
                  </td>
                  <td className="py-3 px-4 font-mono text-[11px] text-slate-500">
                    {repo.github_repo_id}
                  </td>
                  <td className="py-3 px-4">
                    <span className={`px-2 py-0.5 rounded text-[10px] font-bold uppercase ${
                      repo.visibility === 'public'
                        ? 'bg-blue-50 text-blue-700 border border-blue-200'
                        : 'bg-slate-100 text-slate-700 border border-slate-200'
                    }`}>
                      {repo.visibility || (repo.is_private ? 'private' : 'public')}
                    </span>
                  </td>
                  <td className="py-3 px-4">
                    {repo.primary_language ? (
                      <span className="px-2 py-0.5 bg-purple-50 text-purple-700 rounded text-[10px] font-semibold border border-purple-100">
                        {repo.primary_language}
                      </span>
                    ) : (
                      <span className="text-slate-400 text-[10px]">—</span>
                    )}
                  </td>
                  <td className="py-3 px-4 font-mono text-[11px] text-slate-600">
                    {repo.default_branch || 'main'}
                  </td>
                  <td className="py-3 px-4 text-slate-500 text-[11px]">
                    {repo.last_synced_at ? new Date(repo.last_synced_at).toLocaleString() : 'Never'}
                  </td>
                  <td className="py-3 px-4 text-center">
                    <button
                      onClick={() => onToggleRepoStatus(repo)}
                      className={`px-2.5 py-1 rounded-full text-[11px] font-bold transition ${
                        repo.is_active
                          ? 'bg-emerald-100 text-emerald-800 hover:bg-emerald-200'
                          : 'bg-slate-100 text-slate-500 hover:bg-slate-200'
                      }`}
                    >
                      {repo.is_active ? 'Active' : 'Inactive'}
                    </button>
                  </td>
                </tr>
              ))
            )}
          </tbody>
        </table>
      </div>
    </div>
  );
}
