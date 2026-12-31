import React from 'react';
import { useNavigate } from 'react-router-dom';
import { ShieldAlert } from 'lucide-react';
import { useAuth } from '../../context/AuthContext';

/**
 * Keeps a page to the roles that are allowed to use it.
 *
 * The backend already refuses these calls, so this is about not showing someone a page that
 * can only fail. It is not the security boundary and must never be treated as one.
 */
export function RequireRole({ roles, children }) {
  const { user, loading } = useAuth();
  const navigate = useNavigate();

  if (loading) {
    return <div className="p-8 text-xs text-slate-500 font-sans">Checking your access…</div>;
  }

  if (!user || !roles.includes(user.role)) {
    return (
      <div className="flex flex-col items-center justify-center min-h-[50vh] w-full p-8 text-center gap-3 font-sans">
        <div className="w-12 h-12 rounded-full bg-amber-50 text-amber-600 flex items-center justify-center">
          <ShieldAlert className="w-6 h-6" />
        </div>
        <div className="space-y-1">
          <h2 className="text-lg font-bold text-slate-900">You do not have access to this page</h2>
          <p className="text-xs text-slate-500 max-w-sm">
            {roles.length === 1 && roles[0] === 'admin'
              ? 'Only administrators can manage console accounts.'
              : `This page is for: ${roles.join(', ')}.`}
            {user?.role ? ` Your account is a ${user.role}.` : ''}
          </p>
        </div>
        <button
          type="button"
          onClick={() => navigate('/')}
          className="px-4 py-2 rounded-xl bg-slate-900 text-white text-xs font-bold cursor-pointer"
        >
          Back to the dashboard
        </button>
      </div>
    );
  }

  return children;
}

export default RequireRole;
