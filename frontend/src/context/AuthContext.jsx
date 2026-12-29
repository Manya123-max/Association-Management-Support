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

  const login = useCallback(async (email, password) => {
    const res = await apiService.login(email, password);
    // The session has details the sign-in reply does not, such as the person's company.
    return (await refresh()) || res.user;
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
