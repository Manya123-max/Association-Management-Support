import React, { useState, useEffect, useCallback, useMemo } from 'react';
import {
  Users,
  UserPlus,
  RefreshCw,
  AlertTriangle,
  CheckCircle2,
  Shield,
  ShieldCheck,
  Wrench,
  UserX,
  Power,
  RotateCw,
  Search,
  Ban,
  X,
} from 'lucide-react';
import { apiService } from '../services/apiService';
import { useAuth } from '../context/AuthContext';

const ROLE_HELP = {
  admin: 'Can approve anything and manage accounts',
  approver: 'Can approve requests sent to them',
  operator: 'Can run agents and raise requests',
  viewer: 'Read only',
};

function getRoleMeta(role) {
  const r = (role || '').toLowerCase();
  if (r === 'admin') {
    return {
      label: 'Admin',
      cls: 'bg-rn-primary-container text-rn-primary border-rn-primary-border',
    };
  }
  if (r === 'approver') {
    return {
      label: 'Approver',
      cls: 'bg-rn-warning-bg text-rn-warning-text border-rn-warning-border',
    };
  }
  if (r === 'operator') {
    return {
      label: 'Support Engineer',
      cls: 'bg-rn-info-bg text-rn-info-text border-rn-info-border',
    };
  }
  return {
    label: role ? role.charAt(0).toUpperCase() + role.slice(1) : 'Viewer',
    cls: 'bg-rn-surface-muted text-rn-ink-secondary border-rn-border',
  };
}

export function ConsoleUsersPage() {
  const { user: me, methods } = useAuth();
  const [users, setUsers] = useState([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState(null);
  const [banner, setBanner] = useState(null);
  const [busyId, setBusyId] = useState(null);
  const [searchTerm, setSearchTerm] = useState('');

  // Add account 480px drawer
  const [showAddDrawer, setShowAddDrawer] = useState(false);
  const [form, setForm] = useState({ email: '', full_name: '', password: '', role_override: '' });
  const [creating, setCreating] = useState(false);

  // Confirm disable modal
  const [disableTarget, setDisableTarget] = useState(null);

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const data = await apiService.listConsoleUsers();
      setUsers(Array.isArray(data) ? data : []);
    } catch (err) {
      setError(err?.message || 'Could not load accounts.');
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    load();
  }, [load]);

  const handleCreate = async (e) => {
    e.preventDefault();
    setCreating(true);
    setBanner(null);
    setError(null);
    try {
      const created = await apiService.createConsoleUser({
        email: form.email.trim(),
        full_name: form.full_name.trim() || null,
        password: form.password || null,
        role_override: form.role_override || null,
      });
      setBanner({
        tone: created.role === 'viewer' ? 'warning' : 'success',
        text:
          created.role === 'viewer'
            ? `Created ${created.email}, but it came out as a viewer, so it cannot approve. Nobody with that address was found as an administrator in the connected systems.`
            : `Created ${created.email} with the role ${created.role}, worked out from ${
                (created.role_sources || []).map((s) => s.source).join(', ') ||
                'the connected systems'
              }.`,
      });
      setForm({ email: '', full_name: '', password: '', role_override: '' });
      setShowAddDrawer(false);
      await load();
    } catch (err) {
      setError(err?.message || 'The account could not be created.');
    } finally {
      setCreating(false);
    }
  };

  const act = async (id, fn, successText) => {
    setBusyId(id);
    setBanner(null);
    setError(null);
    try {
      await fn();
      setBanner({ tone: 'success', text: successText });
      await load();
    } catch (err) {
      setError(err?.message || 'That did not work.');
    } finally {
      setBusyId(null);
    }
  };

  const counts = useMemo(() => {
    return {
      active: users.filter((u) => u.is_active).length,
      disabled: users.filter((u) => !u.is_active).length,
      admins: users.filter((u) => u.role === 'admin').length,
      approvers: users.filter((u) => u.role === 'approver').length,
      engineers: users.filter((u) => u.role === 'operator' || u.role === 'viewer').length,
    };
  }, [users]);

  const filteredUsers = useMemo(() => {
    const q = searchTerm.trim().toLowerCase();
    if (!q) return users;
    return users.filter(
      (u) =>
        (u.full_name || '').toLowerCase().includes(q) ||
        (u.email || '').toLowerCase().includes(q) ||
        (u.role || '').toLowerCase().includes(q)
    );
  }, [users, searchTerm]);

  return (
    <div className="w-full max-w-[1440px] mx-auto space-y-6 pb-12 font-poppins">
      {/* Header */}
      <div className="flex flex-wrap items-center justify-between gap-4">
        <div>
          <h1 className="font-headline text-[24px] leading-[32px] font-semibold tracking-[-0.3px] text-rn-ink">
            Console Accounts
          </h1>
          <p className="text-[13px] leading-[18px] text-rn-ink-secondary mt-0.5">
            Who can sign in to ResolveNow AI. Roles are derived from connected Salesforce and Jira accounts.
          </p>
        </div>

        <div className="flex items-center gap-2.5">
          <button
            type="button"
            onClick={load}
            className="inline-flex items-center gap-1.5 px-3.5 py-2 rounded-[8px] bg-rn-surface text-rn-ink border border-rn-border hover:bg-rn-surface-muted text-[13px] font-medium transition-colors cursor-pointer"
          >
            <RefreshCw className={`w-4 h-4 ${loading ? 'animate-spin' : ''}`} />
            <span>Refresh</span>
          </button>
          <button
            type="button"
            onClick={() => setShowAddDrawer(true)}
            className="inline-flex items-center gap-1.5 px-4 py-2 rounded-[8px] bg-rn-primary hover:bg-rn-primary-hover text-white text-[13px] font-medium transition-colors cursor-pointer"
          >
            <UserPlus className="w-4 h-4" />
            <span>Add account</span>
          </button>
        </div>
      </div>

      {/* KPI Chips */}
      <div className="flex flex-wrap items-center gap-2.5">
        <div className="inline-flex items-center gap-2 px-4 py-2 rounded-[12px] bg-rn-surface border border-rn-border shadow-sm">
          <CheckCircle2 className="w-4 h-4 text-rn-ink" />
          <span className="text-[13px] font-medium text-rn-ink-secondary">Active</span>
          <span className="text-[15px] font-semibold text-rn-ink tabular-nums">{counts.active}</span>
        </div>
        <div className="inline-flex items-center gap-2 px-4 py-2 rounded-[12px] bg-rn-surface border border-rn-border shadow-sm">
          <UserX className="w-4 h-4 text-rn-ink" />
          <span className="text-[13px] font-medium text-rn-ink-secondary">Disabled</span>
          <span className="text-[15px] font-semibold text-rn-ink tabular-nums">{counts.disabled}</span>
        </div>
        <div className="inline-flex items-center gap-2 px-4 py-2 rounded-[12px] bg-rn-surface border border-rn-border shadow-sm">
          <Shield className="w-4 h-4 text-rn-ink" />
          <span className="text-[13px] font-medium text-rn-ink-secondary">Admins</span>
          <span className="text-[15px] font-semibold text-rn-ink tabular-nums">{counts.admins}</span>
        </div>
        <div className="inline-flex items-center gap-2 px-4 py-2 rounded-[12px] bg-rn-surface border border-rn-border shadow-sm">
          <ShieldCheck className="w-4 h-4 text-rn-ink" />
          <span className="text-[13px] font-medium text-rn-ink-secondary">Approvers</span>
          <span className="text-[15px] font-semibold text-rn-ink tabular-nums">{counts.approvers}</span>
        </div>
        <div className="inline-flex items-center gap-2 px-4 py-2 rounded-[12px] bg-rn-surface border border-rn-border shadow-sm">
          <Wrench className="w-4 h-4 text-rn-ink" />
          <span className="text-[13px] font-medium text-rn-ink-secondary">Support Engineers</span>
          <span className="text-[15px] font-semibold text-rn-ink tabular-nums">{counts.engineers}</span>
        </div>
      </div>

      {/* Banners */}
      {banner && (
        <div
          role="status"
          className={`p-3.5 rounded-[10px] border text-[13px] font-medium flex items-start justify-between gap-3 ${
            banner.tone === 'success'
              ? 'bg-rn-success-bg border-rn-success-border text-rn-success-text'
              : 'bg-rn-warning-bg border-rn-warning-border text-rn-warning-text'
          }`}
        >
          <div className="flex items-start gap-2">
            {banner.tone === 'success' ? (
              <CheckCircle2 className="w-4 h-4 shrink-0 mt-0.5" />
            ) : (
              <AlertTriangle className="w-4 h-4 shrink-0 mt-0.5" />
            )}
            <span>{banner.text}</span>
          </div>
          <button
            type="button"
            onClick={() => setBanner(null)}
            className="p-0.5 rounded hover:bg-white/60 cursor-pointer"
          >
            <X className="w-4 h-4" />
          </button>
        </div>
      )}

      {error && (
        <div
          role="alert"
          className="p-3.5 rounded-[10px] bg-rn-danger-bg border border-rn-danger-border text-rn-danger-text text-[13px] font-medium flex items-start justify-between gap-3"
        >
          <div className="flex items-start gap-2">
            <AlertTriangle className="w-4 h-4 shrink-0 mt-0.5" />
            <span>{error}</span>
          </div>
          <button
            type="button"
            onClick={() => setError(null)}
            className="p-0.5 rounded hover:bg-white/60 cursor-pointer"
          >
            <X className="w-4 h-4" />
          </button>
        </div>
      )}

      {/* Accounts Table */}
      <div className="bg-rn-surface border border-rn-border rounded-[12px] shadow-sm overflow-hidden">
        <div className="px-4 py-3 border-b border-rn-border flex flex-wrap items-center justify-between gap-3">
          <div className="flex items-center gap-2">
            <Users className="w-4 h-4 text-rn-ink" />
            <h2 className="text-[15px] font-semibold text-rn-ink">Accounts</h2>
            <span className="px-2.5 py-0.5 rounded-full bg-rn-surface-muted border border-rn-border text-[12px] font-medium text-rn-ink-variant tabular-nums">
              {filteredUsers.length}
            </span>
          </div>

          <div className="relative">
            <Search className="w-4 h-4 absolute left-3 top-1/2 -translate-y-1/2 text-rn-ink-secondary pointer-events-none" />
            <input
              type="search"
              aria-label="Filter accounts"
              placeholder="Search name or email..."
              value={searchTerm}
              onChange={(e) => setSearchTerm(e.target.value)}
              className="pl-9 pr-3 py-1.5 rounded-[8px] bg-rn-surface-muted border border-rn-border text-[13px] text-rn-ink placeholder:text-rn-ink-secondary focus:bg-rn-surface focus:border-rn-primary focus:outline-none w-60"
            />
          </div>
        </div>

        {loading ? (
          <div className="p-10 text-center text-[13px] text-rn-ink-secondary flex items-center justify-center gap-2">
            <RefreshCw className="w-4 h-4 animate-spin text-rn-primary" />
            <span>Loading accounts...</span>
          </div>
        ) : filteredUsers.length === 0 ? (
          <div className="p-12 text-center flex flex-col items-center justify-center gap-2">
            <Users className="w-8 h-8 text-rn-ink-secondary/40" />
            <p className="text-[14px] font-semibold text-rn-ink">
              {users.length === 0 ? 'No accounts yet' : 'No matching accounts'}
            </p>
            <p className="text-[13px] text-rn-ink-secondary max-w-md">
              {users.length === 0
                ? 'Add the first account to restrict console sign-ins and map roles from Salesforce or Jira.'
                : 'Adjust your search or add a new console account.'}
            </p>
          </div>
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full text-left border-collapse">
              <thead className="bg-rn-surface-muted border-b border-rn-border">
                <tr>
                  <th className="px-4 py-2.5 text-[11px] font-semibold text-rn-ink-variant uppercase">
                    Person
                  </th>
                  <th className="px-4 py-2.5 text-[11px] font-semibold text-rn-ink-variant uppercase">
                    Role
                  </th>
                  <th className="px-4 py-2.5 text-[11px] font-semibold text-rn-ink-variant uppercase">
                    Derived From
                  </th>
                  <th className="px-4 py-2.5 text-[11px] font-semibold text-rn-ink-variant uppercase">
                    State
                  </th>
                  <th className="px-4 py-2.5 text-[11px] font-semibold text-rn-ink-variant uppercase text-right">
                    Actions
                  </th>
                </tr>
              </thead>
              <tbody className="divide-y divide-rn-border">
                {filteredUsers.map((u) => {
                  const isMe =
                    me && (me.email || '').toLowerCase() === (u.email || '').toLowerCase();
                  const roleMeta = getRoleMeta(u.role);
                  const derived =
                    (u.role_sources || []).map((s) => s.source).join(', ') || '—';

                  return (
                    <tr key={u.id} className="hover:bg-rn-surface-muted/60 transition-colors">
                      <td className="px-4 py-3">
                        <p className="text-[13px] font-medium text-rn-ink">
                          {u.full_name || u.email}
                        </p>
                        <p className="text-[12px] text-rn-ink-secondary">
                          {u.email}
                          {isMe ? ' (you)' : ''}
                        </p>
                      </td>
                      <td className="px-4 py-3 whitespace-nowrap">
                        <span
                          className={`inline-flex px-2.5 py-0.5 rounded-[6px] border text-[12px] font-medium ${roleMeta.cls}`}
                        >
                          {roleMeta.label}
                        </span>
                        {u.role_override && (
                          <span className="ml-1.5 text-[11px] text-rn-ink-secondary">
                            (manual)
                          </span>
                        )}
                      </td>
                      <td className="px-4 py-3">
                        <span className="font-sourcecode text-[12px] text-rn-ink-variant">
                          {derived}
                        </span>
                      </td>
                      <td className="px-4 py-3 whitespace-nowrap">
                        {u.is_active ? (
                          <span className="inline-flex items-center gap-1 px-2.5 py-0.5 rounded-[6px] bg-rn-success-bg text-rn-success-text border border-rn-success-border text-[12px] font-medium">
                            <CheckCircle2 className="w-3.5 h-3.5" />
                            <span>Active</span>
                          </span>
                        ) : (
                          <span className="inline-flex items-center gap-1 px-2.5 py-0.5 rounded-[6px] bg-rn-surface-muted text-rn-ink-variant border border-rn-border text-[12px] font-medium">
                            <Ban className="w-3.5 h-3.5" />
                            <span>Disabled</span>
                          </span>
                        )}
                        {!u.email_verified && (
                          <p className="text-[11px] text-rn-warning-text mt-0.5">
                            Address not confirmed
                          </p>
                        )}
                      </td>
                      <td className="px-4 py-3 text-right whitespace-nowrap">
                        <div className="inline-flex items-center justify-end gap-1.5">
                          <button
                            type="button"
                            disabled={busyId === u.id}
                            onClick={() =>
                              act(
                                u.id,
                                () => apiService.resyncConsoleUserRole(u.id),
                                `Re-read the role for ${u.email}.`
                              )
                            }
                            title="Re-read this person's role from Salesforce and Jira"
                            aria-label={`Sync role for ${u.email}`}
                            className="p-1.5 rounded-[6px] text-rn-ink-secondary hover:text-rn-ink hover:bg-rn-surface-muted disabled:opacity-40 cursor-pointer transition-colors"
                          >
                            <RotateCw className="w-4 h-4" />
                          </button>

                          {u.is_active ? (
                            !isMe && (
                              <button
                                type="button"
                                disabled={busyId === u.id}
                                onClick={() => setDisableTarget(u)}
                                title={`Disable ${u.email}`}
                                aria-label={`Disable ${u.email}`}
                                className="p-1.5 rounded-[6px] text-rn-ink-secondary hover:text-rn-danger-text hover:bg-rn-danger-bg disabled:opacity-40 cursor-pointer transition-colors"
                              >
                                <Power className="w-4 h-4" />
                              </button>
                            )
                          ) : (
                            <button
                              type="button"
                              disabled={busyId === u.id}
                              onClick={() =>
                                act(
                                  u.id,
                                  () => apiService.setConsoleUserActive(u.id, true),
                                  `Enabled ${u.email}.`
                                )
                              }
                              className="px-2.5 py-1 rounded-[6px] bg-rn-surface border border-rn-border text-rn-ink hover:bg-rn-surface-muted text-[12px] font-medium cursor-pointer transition-colors disabled:opacity-40"
                            >
                              Re-enable
                            </button>
                          )}
                        </div>
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        )}
      </div>

      {/* Add Account 480px Drawer */}
      {showAddDrawer && (
        <div
          className="fixed inset-0 z-40 flex justify-end bg-rn-ink/30"
          onClick={() => setShowAddDrawer(false)}
        >
          <aside
            aria-label="Add account"
            onClick={(e) => e.stopPropagation()}
            className="w-full max-w-[480px] bg-rn-surface border-l border-rn-border h-full flex flex-col justify-between shadow-lg"
          >
            <div className="p-5 border-b border-rn-border flex items-start justify-between gap-3">
              <div>
                <h2 className="text-[15px] font-semibold text-rn-ink">Add an account</h2>
                <p className="text-[12px] text-rn-ink-secondary mt-1">
                  Use the email address the person has in Salesforce or Jira so their role can be matched.
                </p>
              </div>
              <button
                type="button"
                onClick={() => setShowAddDrawer(false)}
                aria-label="Close drawer"
                className="w-8 h-8 rounded-[6px] border border-rn-border bg-rn-surface hover:bg-rn-surface-muted flex items-center justify-center shrink-0 cursor-pointer"
              >
                <X className="w-4 h-4 text-rn-ink" />
              </button>
            </div>

            <form
              id="add-account-form"
              onSubmit={handleCreate}
              className="flex-1 overflow-y-auto p-5 space-y-4"
            >
              <div>
                <label
                  htmlFor="acc-email"
                  className="block text-[13px] font-medium text-rn-ink mb-1"
                >
                  Email
                </label>
                <input
                  id="acc-email"
                  type="email"
                  required
                  value={form.email}
                  onChange={(e) => setForm({ ...form, email: e.target.value })}
                  placeholder="person@4cecloudlabs.com"
                  className="w-full px-3 py-2 rounded-[8px] bg-rn-surface border border-rn-border text-[13px] text-rn-ink focus:border-rn-primary focus:outline-none"
                />
              </div>

              <div>
                <label
                  htmlFor="acc-name"
                  className="block text-[13px] font-medium text-rn-ink mb-1"
                >
                  Full name (optional)
                </label>
                <input
                  id="acc-name"
                  type="text"
                  value={form.full_name}
                  onChange={(e) => setForm({ ...form, full_name: e.target.value })}
                  placeholder="Optional"
                  className="w-full px-3 py-2 rounded-[8px] bg-rn-surface border border-rn-border text-[13px] text-rn-ink focus:border-rn-primary focus:outline-none"
                />
              </div>

              <div>
                <label
                  htmlFor="acc-pass"
                  className="block text-[13px] font-medium text-rn-ink mb-1"
                >
                  Starting password
                </label>
                <input
                  id="acc-pass"
                  type="password"
                  required={!methods.salesforce}
                  value={form.password}
                  onChange={(e) => setForm({ ...form, password: e.target.value })}
                  placeholder="At least 12 characters, with a number"
                  className="w-full px-3 py-2 rounded-[8px] bg-rn-surface border border-rn-border text-[13px] text-rn-ink focus:border-rn-primary focus:outline-none"
                />
                <p className="text-[12px] text-rn-ink-secondary mt-1">
                  They will be asked to change it after signing in.
                  {methods.salesforce && ' Leave empty if they will sign in with Salesforce.'}
                </p>
              </div>

              <div>
                <label
                  htmlFor="acc-role"
                  className="block text-[13px] font-medium text-rn-ink mb-1"
                >
                  Role
                </label>
                <select
                  id="acc-role"
                  value={form.role_override}
                  onChange={(e) => setForm({ ...form, role_override: e.target.value })}
                  className="w-full px-3 py-2 rounded-[8px] bg-rn-surface border border-rn-border text-[13px] text-rn-ink focus:border-rn-primary focus:outline-none cursor-pointer"
                >
                  <option value="">Work it out from the connected systems</option>
                  {Object.keys(ROLE_HELP).map((r) => (
                    <option key={r} value={r}>
                      {r} — {ROLE_HELP[r]}
                    </option>
                  ))}
                </select>
              </div>
            </form>

            <div className="p-4 border-t border-rn-border flex justify-end gap-2.5">
              <button
                type="button"
                onClick={() => setShowAddDrawer(false)}
                className="px-4 py-2 rounded-[8px] border border-rn-border bg-rn-surface text-rn-ink hover:bg-rn-surface-muted text-[13px] font-medium cursor-pointer"
              >
                Cancel
              </button>
              <button
                type="submit"
                form="add-account-form"
                disabled={creating}
                className="px-4 py-2 rounded-[8px] bg-rn-primary hover:bg-rn-primary-hover text-white text-[13px] font-medium cursor-pointer disabled:opacity-50"
              >
                {creating ? 'Creating...' : 'Create account'}
              </button>
            </div>
          </aside>
        </div>
      )}

      {/* Confirm Disable Modal */}
      {disableTarget && (
        <div
          className="fixed inset-0 z-50 flex items-center justify-center bg-rn-ink/40 p-4"
          onClick={() => setDisableTarget(null)}
        >
          <div
            role="dialog"
            aria-modal="true"
            aria-labelledby="disable-modal-title"
            onClick={(e) => e.stopPropagation()}
            className="w-full max-w-md bg-rn-surface border border-rn-border rounded-[12px] p-5 shadow-lg space-y-4"
          >
            <div className="flex items-start gap-3">
              <AlertTriangle className="w-5 h-5 text-rn-warning-text shrink-0 mt-0.5" />
              <div>
                <h2 id="disable-modal-title" className="text-[15px] font-semibold text-rn-ink">
                  Disable account?
                </h2>
                <p className="text-[13px] text-rn-ink-secondary mt-1">
                  {disableTarget.full_name || disableTarget.email} will immediately lose access to ResolveNow AI and pending approvals.
                </p>
              </div>
            </div>
            <div className="flex justify-end gap-2.5">
              <button
                type="button"
                onClick={() => setDisableTarget(null)}
                className="px-4 py-2 rounded-[8px] border border-rn-border bg-rn-surface text-rn-ink hover:bg-rn-surface-muted text-[13px] font-medium cursor-pointer"
              >
                Cancel
              </button>
              <button
                type="button"
                disabled={busyId === disableTarget.id}
                onClick={async () => {
                  const target = disableTarget;
                  setDisableTarget(null);
                  await act(
                    target.id,
                    () => apiService.setConsoleUserActive(target.id, false),
                    `Disabled ${target.email}.`
                  );
                }}
                className="px-4 py-2 rounded-[8px] bg-rn-danger hover:opacity-90 text-white text-[13px] font-medium cursor-pointer disabled:opacity-50"
              >
                Disable account
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}

export default ConsoleUsersPage;
