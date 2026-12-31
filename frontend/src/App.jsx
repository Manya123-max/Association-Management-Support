import React, { Suspense, lazy } from 'react';
import { BrowserRouter as Router, Routes, Route, Navigate, useLocation } from 'react-router-dom';
import { SearchProvider } from './context/SearchContext';
import { AuthProvider, useAuth } from './context/AuthContext';
import { TicketsProvider } from './context/TicketsContext';
import { MainLayout } from './layouts/MainLayout';
import { ErrorBoundary } from './components/ErrorBoundary';
import { RequireRole } from './components/shared/RequireRole';
import { apiService } from './services/apiService';

const lazyNamed = (loader, exportName) =>
  lazy(() => loader().then((m) => ({ default: m[exportName] })));

const DashboardPage = lazyNamed(() => import('./pages/DashboardPage'), 'DashboardPage');
const TicketsQueuePage = lazyNamed(() => import('./pages/TicketsQueuePage'), 'TicketsQueuePage');
const ResolutionWorkspacePage = lazyNamed(() => import('./pages/ResolutionWorkspacePage'), 'ResolutionWorkspacePage');
const AgentOperationsPage = lazyNamed(() => import('./pages/AgentOperationsPage'), 'AgentOperationsPage');
const NotificationCenterPage = lazyNamed(() => import('./pages/NotificationCenterPage'), 'NotificationCenterPage');
const RaiseIncidentPage = lazyNamed(() => import('./pages/RaiseIncidentPage'), 'RaiseIncidentPage');
const ResolutionHistoryPage = lazyNamed(() => import('./pages/ResolutionHistoryPage'), 'ResolutionHistoryPage');
const SpecialistProfilePage = lazyNamed(() => import('./pages/SpecialistProfilePage'), 'SpecialistProfilePage');
const ProfileSettingsPage = lazyNamed(() => import('./pages/ProfileSettingsPage'), 'ProfileSettingsPage');
const GitHubIntegrationPage = lazyNamed(() => import('./pages/GitHubIntegrationPage'), 'GitHubIntegrationPage');
const EffortBenchmarkPage = lazyNamed(() => import('./pages/EffortBenchmarkPage'), 'EffortBenchmarkPage');
const ApprovalsPage = lazyNamed(() => import('./pages/ApprovalsPage'), 'ApprovalsPage');
const LoginPage = lazyNamed(() => import('./pages/LoginPage'), 'LoginPage');
const ChangePasswordPage = lazyNamed(() => import('./pages/ChangePasswordPage'), 'ChangePasswordPage');
const ApprovalReviewPage = lazyNamed(() => import('./pages/ApprovalReviewPage'), 'ApprovalReviewPage');
const CompaniesPage = lazyNamed(() => import('./pages/CompaniesPage'), 'CompaniesPage');
const ConsoleUsersPage = lazyNamed(() => import('./pages/ConsoleUsersPage'), 'ConsoleUsersPage');

function PageFallback() {
  return (
    <div className="min-h-[40vh] flex items-center justify-center text-xs text-slate-500 font-sans">
      Loading workspace…
    </div>
  );
}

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
          <Suspense fallback={<PageFallback />}>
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
                    <TicketsProvider>
                    <MainLayout onSimulateInflux={handleSimulateInflux}>
                      <ErrorBoundary>
                        <Suspense fallback={<PageFallback />}>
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
                          path="/companies"
                          element={
                            <RequireRole roles={['admin']}>
                              <CompaniesPage />
                            </RequireRole>
                          }
                        />
                        <Route
                          path="/users"
                          element={
                            <RequireRole roles={['admin']}>
                              <ConsoleUsersPage />
                            </RequireRole>
                          }
                        />
                        </Routes>
                        </Suspense>
                      </ErrorBoundary>
                    </MainLayout>
                    </TicketsProvider>
                  </SearchProvider>
                </RequireSignIn>
              }
            />
          </Routes>
          </Suspense>
        </AuthProvider>
      </Router>
    </ErrorBoundary>
  );
}

export default App;
