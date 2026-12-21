import React from 'react';
import { BrowserRouter as Router, Routes, Route, Navigate } from 'react-router-dom';
import { SearchProvider } from './context/SearchContext';
import { MainLayout } from './layouts/MainLayout';
import { ErrorBoundary } from './components/ErrorBoundary';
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
import { apiService } from './services/apiService';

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
      <SearchProvider>
        <Router>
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
              </Routes>
            </ErrorBoundary>
          </MainLayout>
        </Router>
      </SearchProvider>
    </ErrorBoundary>
  );
}

export default App;
