import { api } from './httpClient';

export const benchmarksApi = {
  async uploadHistoricalTicketsSheet(file) {
    const formData = new FormData();
    formData.append('file', file);
    return await api('/effort-analysis/upload', {
      method: 'POST',
      body: formData
    });
  },

  async listEffortDatasets() {
    return await api('/effort-analysis/datasets');
  },

  async getEffortDataset(datasetId, limit = 200, offset = 0) {
    return await api(`/effort-analysis/datasets/${datasetId}?limit=${limit}&offset=${offset}`);
  },

  async getActualAgentBenchmark() {
    return await api('/effort-analysis/agent-benchmark');
  },

  async getSimilarTicketMatches(datasetId, minSimilarity = 0.15, topK = 5) {
    return await api(`/effort-analysis/datasets/${datasetId}/similar-matches?min_similarity=${minSimilarity}&top_k=${topK}`);
  },

  async getEffortOverviewV2(datasetId, filters = {}) {
    const params = new URLSearchParams();
    Object.entries(filters).forEach(([k, v]) => {
      if (v && v !== 'ALL') params.set(k, v);
    });
    const qs = params.toString();
    return await api(`/effort-analysis/datasets/${datasetId}/overview${qs ? `?${qs}` : ''}`);
  },

  async getEffortTicketDrilldown(datasetId, ticketId) {
    return await api(`/effort-analysis/datasets/${datasetId}/tickets/${encodeURIComponent(ticketId)}`);
  },

  async deleteEffortDataset(datasetId) {
    return await api(`/effort-analysis/datasets/${datasetId}`, { method: 'DELETE' });
  },

  async getEffortPredictions(datasetId) {
    return await api(`/effort-analysis/datasets/${datasetId}/predictions`);
  },

  async getTicketPredictionEvidence(datasetId, ticketId) {
    return await api(`/effort-analysis/datasets/${datasetId}/tickets/${encodeURIComponent(ticketId)}/prediction`);
  },

  async recordTicketActualOutcome(datasetId, ticketId, payload) {
    return await api(`/effort-analysis/datasets/${datasetId}/tickets/${encodeURIComponent(ticketId)}/actual-outcome`, {
      method: 'POST',
      body: JSON.stringify(payload)
    });
  },

  async getPredictionModels() {
    return await api('/effort-analysis/predictions/models');
  },

  async evaluatePredictionModels() {
    return await api('/effort-analysis/predictions/evaluate', { method: 'POST' });
  }
};
