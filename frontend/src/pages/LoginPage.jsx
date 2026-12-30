import React, { useState, useEffect } from 'react';
import { useNavigate, useLocation } from 'react-router-dom';
import { Sparkles, LogIn, AlertTriangle, Cloud } from 'lucide-react';
import { useAuth } from '../context/AuthContext';
import { apiService } from '../services/apiService';

export function LoginPage() {
  const navigate = useNavigate();
  const location = useLocation();
  const { user, methods, login, loading } = useAuth();

  const [email, setEmail] = useState('');
  const [password, setPassword] = useState('');
  const [error, setError] = useState(null);
  const [submitting, setSubmitting] = useState(false);

  const nextPath = new URLSearchParams(location.search).get('next') || '/';

  useEffect(() => {
    // Salesforce sends people back here with a message when sign-in could not be completed.
    const failure = new URLSearchParams(location.search).get('error');
    if (failure) setError(failure);
  }, [location.search]);

  useEffect(() => {
    if (!loading && user) navigate(nextPath, { replace: true });
  }, [user, loading, nextPath, navigate]);

  const handleSubmit = async (e) => {
    e.preventDefault();
    setSubmitting(true);
    setError(null);
    try {
      await login(email.trim(), password);
      navigate(nextPath, { replace: true });
    } catch (err) {
      setError(err?.message || 'Could not sign you in.');
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <div className="min-h-screen w-full flex items-center justify-center bg-slate-50 p-6 font-sans">
      <div className="w-full max-w-sm space-y-6">
        <div className="flex flex-col items-center gap-2 text-center">
          <div className="w-12 h-12 rounded-2xl bg-purple-600 text-white flex items-center justify-center shadow-sm">
            <Sparkles className="w-6 h-6" />
          </div>
          <div>
            <h1 className="text-xl font-extrabold text-slate-900 tracking-tight">ResolveNow AI</h1>
            <p className="text-xs text-slate-500">Sign in to the operations console</p>
          </div>
        </div>

        <div className="bg-white rounded-2xl border border-slate-200/80 shadow-xs p-6 space-y-4">
          {error && (
            <div role="alert" className="p-3 rounded-lg bg-rose-50 border border-rose-200 text-xs text-rose-700 flex items-start gap-2">
              <AlertTriangle className="w-4 h-4 shrink-0 mt-0.5" />
              <span>{error}</span>
            </div>
          )}

          <form onSubmit={handleSubmit} className="space-y-3">
            <div className="space-y-1">
              <label htmlFor="email" className="text-xs font-semibold text-slate-700">Email</label>
              <input
                id="email"
                type="email"
                required
                autoComplete="username"
                value={email}
                onChange={(e) => setEmail(e.target.value)}
                className="w-full px-3 py-2 rounded-xl border border-slate-200 text-sm text-slate-800 focus:outline-none focus:ring-2 focus:ring-purple-200"
                placeholder="you@company.com"
              />
            </div>
            <div className="space-y-1">
              <label htmlFor="password" className="text-xs font-semibold text-slate-700">Password</label>
              <input
                id="password"
                type="password"
                required
                autoComplete="current-password"
                value={password}
                onChange={(e) => setPassword(e.target.value)}
                className="w-full px-3 py-2 rounded-xl border border-slate-200 text-sm text-slate-800 focus:outline-none focus:ring-2 focus:ring-purple-200"
                placeholder="Your password"
              />
            </div>
            <button
              type="submit"
              disabled={submitting}
              className="w-full inline-flex items-center justify-center gap-2 px-4 py-2.5 rounded-xl bg-purple-600 hover:bg-purple-700 disabled:opacity-50 text-white text-sm font-bold transition-colors cursor-pointer"
            >
              <LogIn className="w-4 h-4" />
              {submitting ? 'Signing in…' : 'Sign in'}
            </button>
          </form>

          {methods.salesforce && (
            <>
              <div className="flex items-center gap-3 text-[11px] text-slate-400">
                <span className="h-px bg-slate-200 flex-1" />
                or
                <span className="h-px bg-slate-200 flex-1" />
              </div>
              <a
                href={apiService.salesforceSignInUrl(nextPath)}
                className="w-full inline-flex items-center justify-center gap-2 px-4 py-2.5 rounded-xl bg-white border border-slate-200 hover:bg-slate-50 text-slate-700 text-sm font-bold transition-colors cursor-pointer"
              >
                <Cloud className="w-4 h-4 text-blue-600" />
                Sign in with Salesforce
              </a>
              <a
                href={apiService.salesforceSignInUrl(nextPath, true)}
                className="block text-center text-[11px] font-semibold text-purple-700 hover:text-purple-900"
              >
                Use a Salesforce sandbox instead
              </a>
            </>
          )}

          {!methods.self_signup && (
            <p className="text-[11px] text-slate-500 text-center">
              Accounts are created by an administrator. Ask yours if you cannot sign in.
            </p>
          )}
        </div>
      </div>
    </div>
  );
}

export default LoginPage;
