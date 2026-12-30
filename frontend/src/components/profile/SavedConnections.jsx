import React, { useState } from 'react';
import { Pencil } from 'lucide-react';

const ACTION =
  'text-[11px] font-semibold text-purple-700 hover:text-purple-900 cursor-pointer disabled:opacity-50 disabled:cursor-default';

function Badge({ children, tone = 'slate' }) {
  const tones = {
    green: 'bg-emerald-50 text-emerald-700 border-emerald-200',
    red: 'bg-rose-50 text-rose-700 border-rose-200',
    slate: 'bg-slate-100 text-slate-600 border-slate-200'
  };
  return (
    <span className={`px-1.5 py-0.5 rounded-full text-[10px] font-bold border shrink-0 ${tones[tone]}`}>
      {children}
    </span>
  );
}

function NameEditor({ connection, onSave, onClose }) {
  const [value, setValue] = useState(connection.label || '');
  const save = (e) => {
    e.preventDefault();
    onSave(value);
  };
  return (
    <form onSubmit={save} className="flex items-center gap-2">
      <input
        autoFocus
        aria-label={`Name for ${connection.name}`}
        maxLength={120}
        placeholder={connection.external_org_name || 'Name'}
        value={value}
        onChange={(e) => setValue(e.target.value)}
        className="flex-1 min-w-0 px-2 py-1 rounded-lg border border-slate-200 text-xs text-slate-900"
      />
      <button type="submit" className={ACTION}>Save</button>
      <button type="button" onClick={onClose} className="text-[11px] font-semibold text-slate-500 cursor-pointer">
        Cancel
      </button>
    </form>
  );
}

/** The saved orgs or sites of one platform, with the one tickets use marked as the default. */
export function SavedConnections({ card, canManage, canReconnect, busyId, onMakeDefault, onTest, onReconnect, onRename, onDisconnect }) {
  const [editingId, setEditingId] = useState(null);
  const connections = card.connections || [];
  if (connections.length === 0) return null;

  const envInUse = !connections.some((c) => c.is_default);
  const rename = async (connection, label) => {
    await onRename(connection, label);
    setEditingId(null);
  };

  return (
    <div className="space-y-1.5">
      <h4 className="text-xs font-semibold text-slate-500 px-1">
        {card.provider === 'salesforce' ? 'Saved orgs' : 'Saved sites'}
      </h4>
      <ul className="rounded-xl border border-slate-200/70 bg-white divide-y divide-slate-100">
        {connections.map((c) => {
          const busy = busyId === c.id;
          const signedOut = c.status === 'disconnected';
          return (
            <li key={c.id} className="p-3 space-y-1.5">
              {editingId === c.id ? (
                <NameEditor connection={c} onSave={(label) => rename(c, label)} onClose={() => setEditingId(null)} />
              ) : (
                <div className="flex items-center gap-1.5">
                  <span className="text-xs font-bold text-slate-800 truncate" title={c.name}>{c.name}</span>
                  {canManage && (
                    <button
                      type="button"
                      aria-label={`Rename ${c.name}`}
                      onClick={() => setEditingId(c.id)}
                      className="text-slate-400 hover:text-slate-700 cursor-pointer shrink-0"
                    >
                      <Pencil className="w-3 h-3" />
                    </button>
                  )}
                  <span className="ml-auto flex gap-1">
                    {c.is_default && <Badge tone="green">Default</Badge>}
                    {signedOut && <Badge>Signed out</Badge>}
                    {c.status === 'error' && <Badge tone="red">Needs attention</Badge>}
                  </span>
                </div>
              )}
              <p className="text-[11px] text-slate-500 truncate" title={c.instance_url || ''}>
                {card.provider === 'salesforce' && <span className="capitalize">{c.environment} · </span>}
                {(c.instance_url || '').replace('https://', '')}
              </p>
              {c.last_error && <p className="text-[11px] text-rose-700 break-words">{c.last_error}</p>}
              <div className="flex flex-wrap gap-x-3 gap-y-1">
                {canManage && !c.is_default && c.connected && (
                  <button type="button" disabled={busy} onClick={() => onMakeDefault(c)} className={ACTION}>
                    Make default
                  </button>
                )}
                {!signedOut && (
                  <button type="button" disabled={busy} onClick={() => onTest(c)} className={ACTION}>
                    {busy ? 'Working…' : 'Test'}
                  </button>
                )}
                {canReconnect && (
                  <button type="button" disabled={busy} onClick={() => onReconnect(c)} className={ACTION}>
                    Reconnect
                  </button>
                )}
                {canManage && !signedOut && (
                  <button
                    type="button"
                    disabled={busy}
                    onClick={() => onDisconnect(c)}
                    className="text-[11px] font-semibold text-rose-600 hover:text-rose-800 cursor-pointer disabled:opacity-50"
                  >
                    Disconnect
                  </button>
                )}
              </div>
            </li>
          );
        })}
        {card.env_available && (
          <li className="p-3 flex items-center gap-3">
            <span className="text-xs font-bold text-slate-800">.env credentials</span>
            <span className="ml-auto">
              {envInUse ? (
                <Badge tone="green">Default</Badge>
              ) : (
                canManage && (
                  <button type="button" onClick={() => onMakeDefault(null)} className={ACTION}>Make default</button>
                )
              )}
            </span>
          </li>
        )}
      </ul>
    </div>
  );
}
