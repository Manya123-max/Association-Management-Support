import { useState, useEffect, useCallback } from 'react';
import { apiService } from '../services/apiService';
import { useSearch } from '../context/SearchContext';
import { useTicketsContext } from '../context/TicketsContext';

export function useTickets(initialFilters = {}) {
  const shared = useTicketsContext();
  const hasCustomInitial = initialFilters && Object.keys(initialFilters).length > 0;

  const [tickets, setTickets] = useState([]);
  const [loading, setLoading] = useState(true);
  const [filters, setFilters] = useState(initialFilters);
  const { searchTerm } = useSearch();

  const activeSearch = filters.search !== undefined ? filters.search : searchTerm;

  const fetchTickets = useCallback(async (force = false) => {
    if (shared && !hasCustomInitial) {
      return shared.refreshTickets(force);
    }
    setLoading(true);
    try {
      const activeFilters = { ...filters, search: activeSearch, force };
      const data = await apiService.getTickets(activeFilters);
      setTickets(data);
      return data;
    } catch (err) {
      console.error("Failed to load tickets", err);
      return [];
    } finally {
      setLoading(false);
    }
  }, [shared, hasCustomInitial, filters, activeSearch]);

  useEffect(() => {
    if (!shared || hasCustomInitial) {
      fetchTickets();
    }
  }, [shared, hasCustomInitial, fetchTickets]);

  if (shared && !hasCustomInitial) {
    return shared;
  }

  const updateFilters = (newFilters) => {
    setFilters(prev => ({ ...prev, ...newFilters }));
  };

  const approveAction = async (ticketId, actionDetails = {}) => {
    let payload = typeof actionDetails === 'object' && actionDetails !== null ? { ...actionDetails } : {};
    if (!payload.plan_hash) {
      try {
        const pending = await apiService.getPendingPlan(ticketId);
        if (pending?.plan_hash) {
          payload.plan_hash = pending.plan_hash;
        }
      } catch (e) {
        console.warn(`Could not pre-fetch pending plan for ${ticketId}:`, e);
      }
    }
    const res = await apiService.approveAgentAction(ticketId, payload);
    await fetchTickets(true);
    return res;
  };

  const simulateInflux = async () => {
    const newTicket = await apiService.simulateInflux();
    await fetchTickets(true);
    return newTicket;
  };

  return {
    tickets,
    loading,
    filters,
    updateFilters,
    refresh: fetchTickets,
    refreshTickets: fetchTickets,
    approveAction,
    approveAgentAction: approveAction,
    simulateInflux
  };
}
