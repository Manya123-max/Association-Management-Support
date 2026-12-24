import React from 'react';
import { BrowserRouter as Router, Routes, Route, Navigate, useLocation } from 'react-router-dom';
import { SearchProvider } from './context/SearchContext';
import { AuthProvider, useAuth } from './context/AuthContext';
import { MainLayout } from './layouts/MainLayout';
import { ErrorBoundary } from './components/ErrorBoundary';
import { RequireRole } from './components/shared/RequireRole';
import { DashboardPage } from './pages/DashboardPage';
import { TicketsQueuePage } from './pages/TicketsQueuePage';
import { ResolutionWorkspacePage } from './pages/ResolutionWorkspacePage';
import { AgentOperationsPage } from './pages/AgentOperationsPage';
import { NotificationCenterPage } from './pages/NotificationCenterPage';
import { RaiseIncidentPage } from './pages/RaiseIncidentPage';
import { ResolutionHistoryPage } from './pages/ResolutionHistoryPage';
import { SpecialistProfilePage } from './pages/SpecialistProfilePage';
import { ProfileSettingsPage } from './pages/ProfileSettingsPage';
import { GitHubIntegrationPage } from './pages/GitHubIntegrationPage';
import { EffortBenchmarkPage } from './pages/EffortBenchmarkPage';
import { ApprovalsPage } from './pages/ApprovalsPage';
import { LoginPage } from './pages/LoginPage';
import { ChangePasswordPage } from './pages/ChangePasswordPage';
import { ApprovalReviewPage } from './pages/ApprovalReviewPage';
import { ConsoleUsersPage } from './pages/ConsoleUsersPage';
import { apiService } from './services/apiService';

function RequireSignIn({ children }) {
  const { user, loading } = useAuth();
  const location = useLocation();

  if (loading) {
    return (
      <div className="min-h-screen flex items-center justify-center text-xs text-slate-500 font-sans">
        Checking your sign-in…
      </div>
    );
  }
  if (!user) {
    const next = encodeURIComponent(location.pathname + location.search);
    return <Navigate to={`/login?next=${next}`} replace />;
  }
  if (user.must_change_password && location.pathname !== '/change-password') {
    return <Navigate to="/change-password" replace />;
  }
  return children;
}

export function App() {
  React.useEffect(() => {
    // If GitHub redirected to root or any non-integrations route with installation_id, forward immediately
    const params = new URLSearchParams(window.location.search);
    if (params.get('installation_id') && window.location.pathname !== '/integrations') {
      window.location.replace(`/integrations${window.location.search}`);
    }
  }, []);

  const handleSimulateInflux = async () => {
    await apiService.simulateInflux();
    window.location.reload();
  };

  return (
    <ErrorBoundary>
      <Router>
        <AuthProvider>
          <Routes>
            <Route path="/login" element={<LoginPage />} />
            <Route
              path="/change-password"
              element={
                <RequireSignIn>
                  <ChangePasswordPage />
                </RequireSignIn>
              }
            />
            <Route path="/approvals/:requestId" element={<ApprovalReviewPage />} />
            <Route
              path="*"
              element={
                <RequireSignIn>
                  <SearchProvider>
                    <MainLayout onSimulateInflux={handleSimulateInflux}>
                      <ErrorBoundary>
                        <Routes>
                <Route path="/" element={<DashboardPage />} />
                <Route path="/tickets" element={<TicketsQueuePage />} />
                <Route path="/tickets/:ticketId" element={<ResolutionWorkspacePage />} />
                <Route path="/agent-operations" element={<AgentOperationsPage />} />
                <Route path="/agent-control" element={<Navigate to="/agent-operations" replace />} />
                <Route path="/agent-registry" element={<Navigate to="/agent-operations" replace />} />
                <Route path="/execution-traces" element={<Navigate to="/history" replace />} />
                <Route path="/performance-analytics" element={<Navigate to="/" replace />} />
                <Route path="/notifications" element={<NotificationCenterPage />} />
                <Route path="/raise-incident" element={<RaiseIncidentPage />} />
                <Route path="/history" element={<ResolutionHistoryPage />} />
                <Route path="/profile" element={<ProfileSettingsPage />} />
                <Route path="/settings/profile" element={<ProfileSettingsPage />} />
                <Route path="/specialist-profile" element={<SpecialistProfilePage />} />
                <Route path="/integrations" element={<GitHubIntegrationPage />} />
                <Route path="/effort-benchmark" element={<EffortBenchmarkPage />} />
                <Route path="/approvals" element={<ApprovalsPage />} />
                        <Route
                          path="/users"
                          element={
                            <RequireRole roles={['admin']}>
                              <ConsoleUsersPage />
                            </RequireRole>
                          }
                        />
                        </Routes>
                      </ErrorBoundary>
                    </MainLayout>
                  </SearchProvider>
                </RequireSignIn>
              }
            />
          </Routes>
        </AuthProvider>
      </Router>
    </ErrorBoundary>
  );
}

export default App;
