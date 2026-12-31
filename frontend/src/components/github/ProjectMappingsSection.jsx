import React from 'react';
import { Layers, Plus, Trash2 } from 'lucide-react';

export function ProjectMappingsSection({
  selectedProjectKey,
  onSelectProjectKey,
  availableProjects,
  mappingsLoading,
  projectMappings,
  onOpenAddMapping,
  onRemoveMapping,
}) {
  return (
    <div className="bg-white rounded-xl border border-slate-200 p-5 shadow-xs space-y-4">
      <div className="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-3">
        <div>
          <h2 className="text-sm font-bold text-slate-800 flex items-center gap-2">
            <Layers className="w-4 h-4 text-purple-600" />
            Jira Project-to-Repository Mappings
          </h2>
          <p className="text-xs text-slate-500 mt-0.5">
            Configure which repositories Jira tickets are authorized to target.
          </p>
        </div>

        <div className="flex items-center gap-2">
          <div className="flex items-center gap-1.5">
            <span className="text-xs font-semibold text-slate-600">Jira Project:</span>
            <select
              value={selectedProjectKey}
              onChange={(e) => onSelectProjectKey(e.target.value.toUpperCase())}
              className="px-2.5 py-1 text-xs font-mono font-bold bg-slate-50 border border-slate-200 rounded-lg focus:outline-none focus:ring-1 focus:ring-purple-500 text-slate-800"
            >
              {availableProjects && availableProjects.length > 0 ? (
                availableProjects.map((p) => {
                  const key = p.key || p.jira_project_key || p.id;
                  const name = p.name || key;
                  return (
                    <option key={key} value={key}>
                      {key} ({name})
                    </option>
                  );
                })
              ) : (
                <option value="">No Jira projects found</option>
              )}
            </select>
          </div>

          <button
            onClick={onOpenAddMapping}
            className="px-3 py-1.5 text-xs font-semibold text-white bg-purple-600 rounded-lg hover:bg-purple-700 shadow-xs transition flex items-center gap-1"
          >
            <Plus className="w-3.5 h-3.5" />
            Add Mapping
          </button>
        </div>
      </div>

      {mappingsLoading ? (
        <div className="text-center py-8 text-xs text-slate-400">Loading mappings...</div>
      ) : projectMappings.length === 0 ? (
        <div className="text-center py-8 px-4 bg-slate-50 rounded-lg border border-dashed border-slate-200">
          <Layers className="w-8 h-8 text-slate-300 mx-auto mb-2" />
          <p className="text-xs font-semibold text-slate-700">No repositories mapped to project {selectedProjectKey}.</p>
          <p className="text-[11px] text-slate-500 mt-1">
            Map an authorized repository to allow AI agents to resolve tickets under this Jira project.
          </p>
        </div>
      ) : (
        <div className="space-y-3">
          {projectMappings.map((m) => (
            <div
              key={m.id}
              className="p-4 bg-slate-50/70 border border-slate-200/80 rounded-xl flex flex-col sm:flex-row sm:items-center justify-between gap-3"
            >
              <div className="space-y-1">
                <div className="flex items-center gap-2">
                  <span className="text-xs font-bold text-slate-900">
                    {m.repository?.full_name || m.repository_id}
                  </span>
                  {m.is_primary && (
                    <span className="px-1.5 py-0.5 bg-amber-100 text-amber-800 text-[10px] font-bold rounded">
                      Primary Codebase
                    </span>
                  )}
                  <span className="px-1.5 py-0.5 bg-purple-100 text-purple-700 text-[10px] font-semibold rounded">
                    Priority {m.priority}
                  </span>
                  {m.allow_multi_project_mapping && (
                    <span className="px-1.5 py-0.5 bg-blue-100 text-blue-700 text-[10px] font-semibold rounded">
                      Multi-Project Allowed
                    </span>
                  )}
                </div>
                <div className="text-[11px] text-slate-500 flex items-center gap-3">
                  <span>Branch: <code className="font-mono text-purple-700">{m.branch_mapping_rule}</code></span>
                  <span>•</span>
                  <span>Auto-PR: {m.auto_pr_enabled ? 'Enabled' : 'Disabled'}</span>
                </div>
              </div>

              <div className="flex items-center gap-2 self-end sm:self-auto">
                <button
                  onClick={() => onRemoveMapping(m.repository_id)}
                  className="p-1.5 text-slate-400 hover:text-rose-600 hover:bg-rose-50 rounded-lg transition"
                  title="Remove Mapping"
                >
                  <Trash2 className="w-4 h-4" />
                </button>
              </div>
            </div>
          ))}
        </div>
      )}
    </div>
  );
}
