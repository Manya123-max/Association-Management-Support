import React, { useState } from 'react';
import { useAuth } from '../context/AuthContext';
import { apiService } from '../services/apiService';

const FIELDS = [
  { id: 'current', label: 'Starting password', autoComplete: 'current-password' },
  { id: 'next', label: 'New password', autoComplete: 'new-password' },
  { id: 'repeat', label: 'New password again', autoComplete: 'new-password' }
];

/** Shown instead of the console until a password that someone else set has been replaced. */
export function NewPasswordPage() {
  const { user, login, logout } = useAuth();
  const [values, setValues] = useState({ current: '', next: '', repeat: '' });
  const [error, setError] = useState(null);
  const [saving, setSaving] = useState(false);

  const handleSubmit = async (e) => {
    e.preventDefault();
    if (values.next !== values.repeat) return setError('The two new passwords are not the same.');
    if (values.next === values.current) return setError('Please choose a password different from the starting one.');
    setSaving(true);
    setError(null);
    try {
      await apiService.changePassword(values.current, values.next);
    } catch (err) {
      setError(err?.message || 'Could not change your password.');
      setSaving(false);
      return;
    }
    try {
      // Changing it ended this session, so start a new one with the new password.
      await login(user.email, values.next, user.tenant_id);
    } catch {
      logout();
    }
  };

  return (
    <div className="min-h-screen w-full flex items-center justify-center bg-slate-50 p-6 font-sans">
      <form onSubmit={handleSubmit} className="w-full max-w-sm bg-white rounded-2xl border border-slate-200/80 shadow-xs p-6 space-y-4">
        <div>
          <h1 className="text-base font-bold text-slate-900">Choose your password</h1>
          <p className="text-xs text-slate-500">
            {user.email} is using a starting password. Replace it to continue. Use at least 12 characters, with a letter and a number.
          </p>
        </div>
        {error && (
          <div role="alert" className="p-3 rounded-lg bg-rose-50 border border-rose-200 text-xs text-rose-700">{error}</div>
        )}
        {FIELDS.map((f) => (
          <div key={f.id} className="space-y-1">
            <label htmlFor={f.id} className="text-xs font-semibold text-slate-700">{f.label}</label>
            <input
              id={f.id}
              type="password"
              required
              autoComplete={f.autoComplete}
              value={values[f.id]}
              onChange={(e) => setValues({ ...values, [f.id]: e.target.value })}
              className="w-full px-3 py-2 rounded-xl border border-slate-200 text-sm text-slate-800 focus:outline-none focus:ring-2 focus:ring-purple-200"
            />
          </div>
        ))}
        <button
          type="submit"
          disabled={saving}
          className="w-full px-4 py-2.5 rounded-xl bg-purple-600 hover:bg-purple-700 disabled:opacity-50 text-white text-sm font-bold cursor-pointer"
        >
          {saving ? 'Saving…' : 'Save and continue'}
        </button>
        <button type="button" onClick={logout} className="w-full text-center text-xs text-slate-500 hover:underline cursor-pointer">
          Sign out
        </button>
      </form>
    </div>
  );
}

export default NewPasswordPage;
