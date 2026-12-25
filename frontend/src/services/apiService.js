import { ApiError, formatSalesforceUrl, sanitizeTicket } from './api/httpClient';
import { authApi } from './api/authApi';
import { benchmarksApi } from './api/benchmarksApi';
import { githubApi } from './api/githubApi';
import { ticketsApi } from './api/ticketsApi';

export { ApiError, formatSalesforceUrl, sanitizeTicket };

export const apiService = {
  ...ticketsApi,
  ...authApi,
  ...githubApi,
  ...benchmarksApi,
};
