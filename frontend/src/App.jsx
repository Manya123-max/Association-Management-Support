import React from 'react';
import { BrowserRouter as Router, Routes, Route } from 'react-router-dom';
import { SearchProvider } from './context/SearchContext';
import { MainLayout } from './layouts/MainLayout';
import { DashboardPage } from './pages/DashboardPage';
import { TicketsQueuePage } from './pages/TicketsQueuePage';
import { ResolutionWorkspacePage } from './pages/ResolutionWorkspacePage';
import { AgentOperationsPage } from './pages/AgentOperationsPage';
import { NotificationCenterPage } from './pages/NotificationCenterPage';
import { RaiseIncidentPage } from './pages/RaiseIncidentPage';
import { ResolutionHistoryPage } from './pages/ResolutionHistoryPage';
import { SpecialistProfilePage } from './pages/SpecialistProfilePage';
import { apiService } from './services/apiService';

export function App() {
  const handleSimulateInflux = async () => {
    await apiService.simulateInflux();
    window.location.reload();
  };

  return (
    <SearchProvider>
      <Router>
        <MainLayout onSimulateInflux={handleSimulateInflux}>
          <Routes>
            <Route path="/" element={<DashboardPage />} />
            <Route path="/tickets" element={<TicketsQueuePage />} />
            <Route path="/tickets/:ticketId" element={<ResolutionWorkspacePage />} />
            <Route path="/agent-operations" element={<AgentOperationsPage />} />
            <Route path="/notifications" element={<NotificationCenterPage />} />
            <Route path="/raise-incident" element={<RaiseIncidentPage />} />
            <Route path="/history" element={<ResolutionHistoryPage />} />
            <Route path="/profile" element={<SpecialistProfilePage />} />
          </Routes>
        </MainLayout>
      </Router>
    </SearchProvider>
  );
}

export default App;
