import React, { createContext, useContext, useState, useEffect, useCallback } from 'react';
import { apiService } from '../services/apiService';

const AuthContext = createContext(null);

export function AuthProvider({ children }) {
  const [user, setUser] = useState(null);
  const [methods, setMethods] = useState({ local: true, salesforce: false });
  const [loading, setLoading] = useState(true);

  const refresh = useCallback(async () => {
    try {
      const me = await apiService.getCurrentUser();
      setUser(me);
      return me;
    } catch (err) {
      // 401 simply means nobody is signed in; anything else is still "not signed in" here.
      setUser(null);
      return null;
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    apiService.getSignInMethods().then(setMethods).catch(() => {});
    refresh();
  }, [refresh]);

  // Returns the workspaces to choose from when the account exists in several, otherwise null.
  const login = useCallback(async (email, password, workspace) => {
    const res = await apiService.login(email, password, workspace);
    if (res.choose_workspace) return res.choose_workspace;
    await refresh();
    return null;
  }, [refresh]);

  const logout = useCallback(async () => {
    await apiService.logout();
    setUser(null);
  }, []);

  return (
    <AuthContext.Provider value={{ user, methods, loading, login, logout, refresh }}>
      {children}
    </AuthContext.Provider>
  );
}

export function useAuth() {
  const ctx = useContext(AuthContext);
  if (!ctx) throw new Error('useAuth must be used inside AuthProvider');
  return ctx;
}
