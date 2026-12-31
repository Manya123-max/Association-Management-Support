import React, { createContext, useContext, useState, useEffect, useCallback, useRef } from 'react';
import { apiService } from '../services/apiService';
import { useSearch } from './SearchContext';

const TicketsContext = createContext(null);

export function TicketsProvider({ children }) {
  const [tickets, setTickets] = useState([]);
  const [loading, setLoading] = useState(true);
  const [filters, setFilters] = useState({});
  const { searchTerm } = useSearch();
  const inFlightRef = useRef(null);

  const activeSearch = filters.search !== undefined ? filters.search : searchTerm;

  const fetchTickets = useCallback(async (force = false) => {
    if (inFlightRef.current && !force) {
      return inFlightRef.current;
    }

    setLoading(true);
    const runFetch = (async () => {
      try {
        const activeFilters = { ...filters, search: activeSearch, force };
        const data = await apiService.getTickets(activeFilters);
        setTickets(data);
        return data;
      } catch (err) {
        console.error('Failed to load tickets', err);
        return [];
      } finally {
        setLoading(false);
        inFlightRef.current = null;
      }
    })();

    inFlightRef.current = runFetch;
    return runFetch;
  }, [filters, activeSearch]);

  useEffect(() => {
    fetchTickets();
  }, [fetchTickets]);

  useEffect(() => {
    const unsubscribe = apiService.subscribeToEvents((event) => {
      if (['ticket_created', 'ticket_updated', 'ticket_resolved', 'plan_staged', 'run_completed'].includes(event?.type)) {
        fetchTickets(false);
      }
    });
    const slowFallback = setInterval(() => fetchTickets(false), 60000);
    return () => {
      unsubscribe();
      clearInterval(slowFallback);
    };
  }, [fetchTickets]);

  const updateFilters = useCallback((newFilters) => {
    setFilters((prev) => ({ ...prev, ...newFilters }));
  }, []);

  const approveAction = useCallback(async (ticketId, actionDetails = {}) => {
    const payload = typeof actionDetails === 'object' && actionDetails !== null ? { ...actionDetails } : {};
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
  }, [fetchTickets]);

  const simulateInflux = useCallback(async () => {
    const newTicket = await apiService.simulateInflux();
    await fetchTickets(true);
    return newTicket;
  }, [fetchTickets]);

  return (
    <TicketsContext.Provider
      value={{
        tickets,
        loading,
        filters,
        updateFilters,
        refresh: fetchTickets,
        refreshTickets: fetchTickets,
        approveAction,
        approveAgentAction: approveAction,
        simulateInflux,
      }}
    >
      {children}
    </TicketsContext.Provider>
  );
}

export function useTicketsContext() {
  return useContext(TicketsContext);
}
