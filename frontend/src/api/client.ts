import axios, { AxiosError, type AxiosRequestConfig } from 'axios';
import type { ApiErrorBody } from '@/types/api';

export const API_BASE_URL =
  import.meta.env.VITE_API_BASE_URL?.trim() || 'http://127.0.0.1:8000';

export const apiClient = axios.create({
  baseURL: API_BASE_URL,
  timeout: 20_000,
  headers: { 'Content-Type': 'application/json' },
});

/** Normalized error used by every query and mutation in the application. */
export class ApiError extends Error {
  readonly status: number;
  readonly code: string;
  readonly details?: ApiErrorBody['errors'];

  constructor(body: ApiErrorBody, status: number) {
    super(body.detail || 'The backend request failed.');
    this.name = 'ApiError';
    this.status = status;
    this.code = body.code || 'http_error';
    this.details = body.errors;
  }
}

function normalizeError(error: unknown): ApiError {
  if (error instanceof ApiError) return error;
  if (error instanceof AxiosError) {
    const body = error.response?.data as Partial<ApiErrorBody> | undefined;
    if (body && typeof body.detail === 'string') {
      return new ApiError(
        {
          detail: body.detail,
          code: body.code || 'http_error',
          errors: body.errors,
        },
        error.response?.status ?? 0,
      );
    }
    if (error.code === 'ECONNABORTED') {
      return new ApiError({ detail: 'The backend did not respond in time.', code: 'timeout' }, 0);
    }
    return new ApiError(
      {
        detail: error.message || 'Unable to reach the backend. Is the API running?',
        code: 'network_error',
      },
      error.response?.status ?? 0,
    );
  }
  return new ApiError(
    { detail: error instanceof Error ? error.message : 'Unexpected request failure.', code: 'unknown_error' },
    0,
  );
}

apiClient.interceptors.response.use(
  (response) => response,
  (error: unknown) => Promise.reject(normalizeError(error)),
);

export async function apiGet<T>(url: string, config?: AxiosRequestConfig): Promise<T> {
  const response = await apiClient.get<T>(url, config);
  return response.data;
}

export async function apiPost<T>(url: string, body?: unknown, config?: AxiosRequestConfig): Promise<T> {
  const response = await apiClient.post<T>(url, body, config);
  return response.data;
}

export async function apiPatch<T>(url: string, body?: unknown, config?: AxiosRequestConfig): Promise<T> {
  const response = await apiClient.patch<T>(url, body, config);
  return response.data;
}

export function errorMessage(error: unknown): string {
  return error instanceof Error ? error.message : 'Unexpected error.';
}
