import type { SearchMode, SearchParams, SearchResponse, SearchResult } from "@/types/search";

const DEFAULT_API_BASE_URL = "http://localhost:8000";
export function resolveApiBaseUrl(configured: string | undefined): string {
  if (configured === undefined) return DEFAULT_API_BASE_URL;
  const value = configured.trim();
  if (!value) throw new Error("NEXT_PUBLIC_API_BASE_URL must not be empty.");

  let parsed: URL;
  try {
    parsed = new URL(value);
  } catch {
    throw new Error("NEXT_PUBLIC_API_BASE_URL must be an absolute HTTP(S) API origin.");
  }
  if (
    (parsed.protocol !== "http:" && parsed.protocol !== "https:") ||
    !parsed.hostname ||
    parsed.username ||
    parsed.password ||
    (parsed.pathname !== "" && parsed.pathname !== "/") ||
    parsed.search ||
    parsed.hash
  ) {
    throw new Error("NEXT_PUBLIC_API_BASE_URL must be an HTTP(S) origin without credentials, path, query, or fragment.");
  }
  return parsed.origin;
}

export const API_BASE_URL = resolveApiBaseUrl(process.env.NEXT_PUBLIC_API_BASE_URL);

export class ApiRequestError extends Error {
  readonly status?: number;

  constructor(message: string, status?: number) {
    super(message);
    this.name = "ApiRequestError";
    this.status = status;
  }
}

export interface SubmissionReceipt {
  status: string;
  operation_id?: string;
  doc_id?: number | null;
  duplicate?: boolean;
  duplicate_of?: number;
  generation_id?: string | null;
  search_visibility?: Record<string, unknown>;
  semantic_refresh?: Record<string, unknown>;
  http_status: number;
  retry_after_seconds?: number;
}

export class SubmissionApiError extends ApiRequestError {
  readonly code?: string;
  readonly field?: string;
  readonly operationId?: string;
  readonly docId?: number;

  constructor(
    message: string,
    status: number | undefined,
    code?: string,
    field?: string,
    operationId?: string,
    docId?: number,
  ) {
    super(message, status);
    this.name = "SubmissionApiError";
    this.code = code;
    this.field = field;
    this.operationId = operationId;
    this.docId = docId;
  }
}

export type SubmissionErrorKind = "validation" | "conflict" | "pending" | "server";

export function classifySubmissionError(error: unknown): {
  kind: SubmissionErrorKind;
  canRetrySame: boolean;
  needsNewKey: boolean;
  message: string;
  field?: string;
} {
  const message = error instanceof Error ? error.message : "Document submission failed. Please try again.";
  if (!(error instanceof SubmissionApiError)) {
    return { kind: "server", canRetrySame: true, needsNewKey: false, message };
  }
  if (error.status === 409) {
    return {
      kind: "conflict",
      canRetrySame: false,
      needsNewKey: error.code === "idempotency_key_reused",
      message,
      ...(error.field ? { field: error.field } : {}),
    };
  }
  if (error.status === 422 || error.status === 400 || error.status === 413 || error.status === 415) {
    return { kind: "validation", canRetrySame: false, needsNewKey: false, message, ...(error.field ? { field: error.field } : {}) };
  }
  if (error.status === 503 && error.code === "index_commit_failed") {
    const pending = message.toLowerCase().includes("temporarily unavailable");
    return { kind: pending ? "pending" : "server", canRetrySame: pending, needsNewKey: !pending, message };
  }
  return { kind: "server", canRetrySame: true, needsNewKey: false, message };
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

export function mapSearchResponse(payload: unknown, mode: SearchMode): SearchResponse {
  if (!isRecord(payload) || typeof payload.query !== "string" || !Number.isInteger(payload.total) ||
      (payload.total as number) < 0 || !Array.isArray(payload.results)) {
    throw new ApiRequestError("The search API returned an invalid response.");
  }
  const results: SearchResult[] = payload.results.map((item): SearchResult => {
    if (!isRecord(item) || !Number.isInteger(item.doc_id) || typeof item.score !== "number" ||
        !Number.isFinite(item.score) || typeof item.title !== "string" || typeof item.body !== "string" ||
        !Array.isArray(item.tags) || !item.tags.every((tag) => typeof tag === "string")) {
      throw new ApiRequestError("The search API returned a malformed result.");
    }
    return {
      id: String(item.doc_id),
      relevanceScore: item.score,
      title: item.title,
      excerpt: item.body,
      tags: item.tags,
      ...(typeof item.source === "string" ? { source: item.source } : {}),
      ...(typeof item.source_url === "string" ? { sourceUrl: item.source_url } : {}),
      ...(typeof item.author_display_name === "string" ? { authorDisplayName: item.author_display_name } : {}),
      ...(typeof item.author_profile_url === "string" ? { authorProfileUrl: item.author_profile_url } : {}),
    };
  });
  if ((payload.total as number) < results.length) {
    throw new ApiRequestError("The search API returned an inconsistent result count.");
  }
  const response: SearchResponse = { query: payload.query, mode, total: payload.total as number, results };
  if (isRecord(payload.semantic_coverage)) response.semanticCoverage = payload.semantic_coverage;
  return response;
}

async function requestJson(path: string, signal?: AbortSignal): Promise<unknown> {
  let response: Response;
  try {
    response = await fetch(`${API_BASE_URL}${path}`, { signal, headers: { Accept: "application/json" } });
  } catch (error) {
    if (error instanceof Error && error.name === "AbortError") throw error;
    throw new ApiRequestError("Could not reach the CodeAtlas API.");
  }
  if (!response.ok) {
    let detail = `The CodeAtlas API returned HTTP ${response.status}.`;
    try {
      const body: unknown = await response.json();
      if (isRecord(body) && typeof body.detail === "string") detail = body.detail;
    } catch (error) {
      if (error instanceof Error && error.name === "AbortError") throw error;
      /* Keep the status-based message for non-JSON errors. */
    }
    throw new ApiRequestError(detail, response.status);
  }
  try {
    return await response.json();
  } catch (error) {
    if (error instanceof Error && error.name === "AbortError") throw error;
    throw new ApiRequestError("The CodeAtlas API returned invalid JSON.", response.status);
  }
}

export async function searchQuestions(params: SearchParams, signal?: AbortSignal): Promise<SearchResponse> {
  const query = new URLSearchParams({
    q: params.query,
    limit: String(params.limit ?? 10),
    offset: String(params.offset ?? 0),
    mode: params.mode,
  });
  return mapSearchResponse(await requestJson(`/api/search?${query}`, signal), params.mode);
}

export async function getSuggestions(prefix: string, limit = 5, signal?: AbortSignal): Promise<string[]> {
  const query = new URLSearchParams({ q: prefix, limit: String(limit) });
  const payload = await requestJson(`/api/autocomplete?${query}`, signal);
  if (!isRecord(payload) || typeof payload.query !== "string" || !Array.isArray(payload.suggestions) ||
      !payload.suggestions.every((suggestion) => typeof suggestion === "string")) {
    throw new ApiRequestError("The autocomplete API returned an invalid response.");
  }
  return payload.suggestions;
}

async function submitDocument(path: string, document: unknown, idempotencyKey: string, signal?: AbortSignal): Promise<SubmissionReceipt> {
  const payload = isRecord(document) ? { ...document, idempotency_key: idempotencyKey } : document;
  let response: Response;
  try {
    response = await fetch(`${API_BASE_URL}${path}`, {
      method: "POST",
      signal,
      headers: { Accept: "application/json", "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
  } catch (error) {
    if (error instanceof Error && error.name === "AbortError") throw error;
    throw new ApiRequestError("Could not reach the CodeAtlas API.");
  }

  let body: unknown;
  try {
    body = await response.json();
  } catch (error) {
    if (error instanceof Error && error.name === "AbortError") throw error;
    if (!response.ok) throw new SubmissionApiError(`The CodeAtlas API returned HTTP ${response.status}.`, response.status);
    throw new ApiRequestError("The document API returned invalid JSON.", response.status);
  }

  if (!response.ok) {
    const errorBody = isRecord(body) && isRecord(body.error) ? body.error : undefined;
    throw new SubmissionApiError(
      typeof errorBody?.message === "string" ? errorBody.message : `The CodeAtlas API returned HTTP ${response.status}.`,
      response.status,
      typeof errorBody?.code === "string" ? errorBody.code : undefined,
      typeof errorBody?.field === "string" ? errorBody.field : undefined,
      isRecord(body) && typeof body.operation_id === "string" ? body.operation_id : undefined,
      isRecord(body) && Number.isInteger(body.doc_id) ? body.doc_id as number : undefined,
    );
  }

  if (!isRecord(body) || typeof body.status !== "string" ||
      (body.doc_id !== undefined && body.doc_id !== null && (!Number.isInteger(body.doc_id) || (body.doc_id as number) <= 0)) ||
      (body.operation_id !== undefined && typeof body.operation_id !== "string") ||
      (body.duplicate !== undefined && typeof body.duplicate !== "boolean")) {
    throw new ApiRequestError("The document API returned an invalid response.", response.status);
  }
  if ((response.status === 202 && body.status !== "pending") ||
      (response.status !== 202 && body.status !== "indexed" && body.status !== "duplicate")) {
    throw new ApiRequestError("The document API returned an unexpected submission status.", response.status);
  }
  if (!Number.isInteger(body.doc_id) || (body.doc_id as number) <= 0 ||
      (response.status === 202 && typeof body.operation_id !== "string") ||
      (body.status === "duplicate" && body.duplicate !== true)) {
    throw new ApiRequestError("The document API response is missing its submission confirmation.", response.status);
  }
  const retryAfter = response.headers.get("Retry-After");
  return {
    ...body,
    http_status: response.status,
    ...(retryAfter && Number.isFinite(Number(retryAfter)) ? { retry_after_seconds: Number(retryAfter) } : {}),
  } as SubmissionReceipt;
}

export function submitStructuredDocument(document: unknown, idempotencyKey: string, signal?: AbortSignal): Promise<SubmissionReceipt> {
  return submitDocument("/api/documents", document, idempotencyKey, signal);
}

export function submitTextDocument(document: unknown, idempotencyKey: string, signal?: AbortSignal): Promise<SubmissionReceipt> {
  return submitDocument("/api/documents/text", document, idempotencyKey, signal);
}
