import { useState, useEffect, useCallback } from 'react';
import { apiService } from '../services/apiService';
import { useSearch } from '../context/SearchContext';

export function useTickets(initialFilters = {}) {
  const [tickets, setTickets] = useState([]);
  const [loading, setLoading] = useState(true);
  const [filters, setFilters] = useState(initialFilters);
  const { searchTerm } = useSearch();

  const initialFiltersKey = JSON.stringify(initialFilters);
  useEffect(() => {
    setFilters(prev => ({ ...prev, ...initialFilters }));
  }, [initialFiltersKey]);

  const activeSearch = filters.search !== undefined ? filters.search : searchTerm;

  const fetchTickets = useCallback(async (force = false) => {
    setLoading(true);
    try {
      const activeFilters = { ...filters, search: activeSearch, force: force };
      const data = await apiService.getTickets(activeFilters);
      setTickets(data);
    } catch (err) {
      console.error("Failed to load tickets", err);
    } finally {
      setLoading(false);
    }
  }, [filters, activeSearch]);

  useEffect(() => {
    fetchTickets();
  }, [fetchTickets]);

  const updateFilters = (newFilters) => {
    setFilters(prev => ({ ...prev, ...newFilters }));
  };

  const clearFilters = () => {
    setFilters({});
  };

  const approveAction = async (ticketId, actionDetails) => {
    const res = await apiService.approveAgentAction(ticketId, actionDetails);
    await fetchTickets();
    return res;
  };

  const simulateInflux = async () => {
    const newTicket = await apiService.simulateInflux();
    await fetchTickets();
    return newTicket;
  };

  return {
    tickets,
    loading,
    filters,
    updateFilters,
    clearFilters,
    refresh: fetchTickets,
    refreshTickets: fetchTickets,
    approveAction,
    simulateInflux
  };
}
