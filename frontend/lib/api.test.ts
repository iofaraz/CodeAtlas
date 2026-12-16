import assert from "node:assert/strict";
import { afterEach, test } from "node:test";
import {
  ApiRequestError,
  classifySubmissionError,
  getSuggestions,
  mapSearchResponse,
  resolveApiBaseUrl,
  searchQuestions,
  SubmissionApiError,
  submitStructuredDocument,
  submitTextDocument,
} from "./api.ts";
import { documentPayloadFromJsonFile } from "./document-file.ts";

const originalFetch = globalThis.fetch;
afterEach(() => { globalThis.fetch = originalFetch; });

test("maps backend results without inventing unsupported metadata", () => {
  const mapped = mapSearchResponse({
    query: "trees", total: 21,
    results: [{ doc_id: 17, score: 2.25, title: "Tree traversal", body: "A tree body", tags: ["trees"], source: "hybrid", source_url: "https://cs.stackexchange.com/questions/17", author_display_name: "Ada", author_profile_url: "https://cs.stackexchange.com/users/123" }],
    semantic_coverage: { status: "partial" },
  }, "hybrid");
  assert.deepEqual(mapped, {
    query: "trees", mode: "hybrid", total: 21,
    results: [{ id: "17", relevanceScore: 2.25, title: "Tree traversal", excerpt: "A tree body", tags: ["trees"], source: "hybrid", sourceUrl: "https://cs.stackexchange.com/questions/17", authorDisplayName: "Ada", authorProfileUrl: "https://cs.stackexchange.com/users/123" }],
    semanticCoverage: { status: "partial" },
  });
  assert.equal("votes" in mapped.results[0], false);
  assert.equal("views" in mapped.results[0], false);
  assert.equal("createdAt" in mapped.results[0], false);
});

test("converts Stack Exchange and processed JSON file records to the submission contract", () => {
  assert.deepEqual(documentPayloadFromJsonFile(JSON.stringify({
    Id: 42,
    Title: "Tree traversal",
    Body: "A body",
    Tags: "<trees><python>",
    Score: 12,
    ViewCount: 450,
    CreationDate: "2012-03-17T06:00:44.033",
  })), {
    title: "Tree traversal",
    body: "A body",
    tags: ["trees", "python"],
    metadata: {
      score: 12,
      view_count: 450,
      creation_date: "2012-03-17T06:00:44.033Z",
    },
  });

  assert.deepEqual(documentPayloadFromJsonFile(JSON.stringify({
    title: "Processed",
    body: "Content",
    tags: [],
    score: 2,
    view_count: 3,
    title_tokens: ["ignored derived data"],
  })), {
    title: "Processed",
    body: "Content",
    tags: [],
    metadata: { score: 2, view_count: 3 },
  });
});

test("rejects malformed and multi-record JSON imports", () => {
  assert.throws(() => documentPayloadFromJsonFile("{"), /not valid JSON/);
  assert.throws(() => documentPayloadFromJsonFile("[]"), /one document object/);
});

test("uses the local API default and rejects empty or malformed API origins", () => {
  assert.equal(resolveApiBaseUrl(undefined), "http://localhost:8000");
  assert.equal(resolveApiBaseUrl(" https://api.example/ "), "https://api.example");
  assert.throws(() => resolveApiBaseUrl("  "), /must not be empty/);
  assert.throws(() => resolveApiBaseUrl("/api"), /absolute HTTP\(S\) API origin/);
  assert.throws(() => resolveApiBaseUrl("https://user:pass@api.example"), /without credentials/);
  assert.throws(() => resolveApiBaseUrl("https://api.example/v1"), /without credentials, path/);
});

test("rejects malformed search payloads", () => {
  assert.throws(() => mapSearchResponse({ query: "x", total: 1, results: [{ doc_id: 1 }] }, "keyword"), ApiRequestError);
});

test("sends supported search parameters and maps response", async () => {
  let requested = "";
  globalThis.fetch = async (input) => {
    requested = String(input);
    return new Response(JSON.stringify({ query: "x", total: 0, results: [] }), { status: 200 });
  };
  const result = await searchQuestions({ query: "a tree", mode: "semantic", limit: 7 });
  const url = new URL(requested);
  assert.equal(url.pathname, "/api/search");
  assert.deepEqual(Object.fromEntries(url.searchParams), { q: "a tree", limit: "7", offset: "0", mode: "semantic" });
  assert.deepEqual(result.results, []);
});

test("sends each backend-supported search mode without changing the keyword contract", async () => {
  const modes = ["keyword", "semantic", "hybrid"] as const;
  const requestedModes: string[] = [];
  globalThis.fetch = async (input) => {
    requestedModes.push(new URL(String(input)).searchParams.get("mode") ?? "");
    return new Response(JSON.stringify({ query: "tree", total: 0, results: [] }), { status: 200 });
  };
  for (const mode of modes) {
    await searchQuestions({ query: "tree", mode });
  }
  assert.deepEqual(requestedModes, modes);
});

test("sends a result offset and accepts total hits larger than the current page", async () => {
  let requested = "";
  globalThis.fetch = async (input) => {
    requested = String(input);
    return new Response(JSON.stringify({
      query: "tree", total: 21,
      results: [{ doc_id: 11, score: 1.5, title: "A tree", body: "Details", tags: [] }],
    }), { status: 200 });
  };
  const response = await searchQuestions({ query: "tree", mode: "keyword", limit: 10, offset: 10 });
  assert.equal(new URL(requested).searchParams.get("offset"), "10");
  assert.equal(response.total, 21);
  assert.equal(response.results.length, 1);
});

test("reports API status errors and network failures", async () => {
  globalThis.fetch = async () => new Response(JSON.stringify({ detail: "semantic search is not available" }), { status: 503 });
  await assert.rejects(searchQuestions({ query: "x", mode: "hybrid" }), /semantic search is not available/);
  globalThis.fetch = async () => { throw new TypeError("offline"); };
  await assert.rejects(getSuggestions("tr"), /Could not reach the CodeAtlas API/);
});

test("rejects invalid JSON and preserves aborted requests", async () => {
  globalThis.fetch = async () => new Response("not-json", { status: 200 });
  await assert.rejects(searchQuestions({ query: "x", mode: "keyword" }), /returned invalid JSON/);

  const controller = new AbortController();
  globalThis.fetch = async (_input, init) => new Promise((_resolve, reject) => {
    init?.signal?.addEventListener("abort", () => reject(new DOMException("Aborted", "AbortError")), { once: true });
  });
  const pending = searchQuestions({ query: "x", mode: "keyword" }, controller.signal);
  controller.abort();
  await assert.rejects(pending, (error: unknown) => error instanceof Error && error.name === "AbortError");
});

test("maps autocomplete contract and rejects malformed JSON shapes", async () => {
  let requested = "";
  globalThis.fetch = async (input) => {
    requested = String(input);
    return new Response(JSON.stringify({ query: "tr", suggestions: ["tree"] }), { status: 200 });
  };
  assert.deepEqual(await getSuggestions("tr"), ["tree"]);
  assert.equal(new URL(requested).pathname, "/api/autocomplete");
  assert.equal(new URL(requested).searchParams.get("limit"), "5");
  globalThis.fetch = async () => new Response("{}", { status: 200 });
  await assert.rejects(getSuggestions("tr"), /autocomplete API returned an invalid response/);
});

test("reports autocomplete HTTP errors and supports aborting stale requests", async () => {
  globalThis.fetch = async () => new Response(JSON.stringify({ detail: "autocomplete is not available" }), { status: 503 });
  await assert.rejects(getSuggestions("tr"), /autocomplete is not available/);

  const controller = new AbortController();
  globalThis.fetch = async (_input, init) => new Promise((_resolve, reject) => {
    init?.signal?.addEventListener("abort", () => reject(new DOMException("Aborted", "AbortError")), { once: true });
  });
  const pending = getSuggestions("tree", 5, controller.signal);
  controller.abort();
  await assert.rejects(pending, (error: unknown) => error instanceof Error && error.name === "AbortError");
});

test("constructs structured and text submissions with stable idempotency keys", async () => {
  const requests: Array<{ url: string; init: RequestInit }> = [];
  globalThis.fetch = async (input, init = {}) => {
    requests.push({ url: String(input), init });
    return new Response(JSON.stringify({ status: "indexed", doc_id: 42, duplicate: false }), { status: 201 });
  };
  await submitStructuredDocument({ title: "A title", body: "A body", idempotency_key: "overridden" }, "same-key");
  await submitStructuredDocument({ title: "A title", body: "A body" }, "same-key");
  await submitTextDocument({ title: "Text title", text: "Text body", tags: ["python"] }, "text-key");

  assert.equal(new URL(requests[0].url).pathname, "/api/documents");
  assert.equal(requests[0].init.method, "POST");
  assert.equal((requests[0].init.headers as Record<string, string>)["Content-Type"], "application/json");
  assert.deepEqual(JSON.parse(String(requests[0].init.body)), { title: "A title", body: "A body", idempotency_key: "same-key" });
  assert.deepEqual(JSON.parse(String(requests[1].init.body)), JSON.parse(String(requests[0].init.body)));
  assert.equal(new URL(requests[2].url).pathname, "/api/documents/text");
  assert.deepEqual(JSON.parse(String(requests[2].init.body)), { title: "Text title", text: "Text body", tags: ["python"], idempotency_key: "text-key" });
});

test("handles indexed, duplicate, pending, and malformed submission responses", async () => {
  globalThis.fetch = async () => new Response(JSON.stringify({ status: "indexed", doc_id: 42, duplicate: false }), { status: 201 });
  const indexed = await submitStructuredDocument({ title: "A", body: "B" }, "key");
  assert.equal(indexed.http_status, 201);
  assert.equal(indexed.doc_id, 42);

  globalThis.fetch = async () => new Response(JSON.stringify({ status: "duplicate", duplicate: true, duplicate_of: 42, doc_id: 42 }), { status: 200 });
  const duplicate = await submitStructuredDocument({ title: "A", body: "B" }, "key");
  assert.equal(duplicate.status, "duplicate");

  globalThis.fetch = async () => new Response(JSON.stringify({ status: "pending", operation_id: "op-1", doc_id: 43 }), { status: 202, headers: { "Retry-After": "1" } });
  const pending = await submitStructuredDocument({ title: "A", body: "B" }, "key");
  assert.equal(pending.retry_after_seconds, 1);
  assert.equal(pending.operation_id, "op-1");

  globalThis.fetch = async () => new Response(JSON.stringify({ status: "indexed" }), { status: 201 });
  await assert.rejects(submitStructuredDocument({ title: "A", body: "B" }, "key"), /missing its submission confirmation/);
});

test("maps submission validation, conflict, pending, and terminal errors", async () => {
  globalThis.fetch = async () => new Response(JSON.stringify({ error: { code: "validation_error", message: "title must not be empty", field: "title" } }), { status: 422 });
  let caught: unknown;
  try { await submitStructuredDocument({}, "key"); } catch (error) { caught = error; }
  assert.ok(caught instanceof SubmissionApiError);
  assert.deepEqual(classifySubmissionError(caught), { kind: "validation", canRetrySame: false, needsNewKey: false, message: "title must not be empty", field: "title" });

  globalThis.fetch = async () => new Response(JSON.stringify({ error: { code: "idempotency_key_reused", message: "Idempotency key was used for a different request" } }), { status: 409 });
  try { await submitTextDocument({}, "key"); } catch (error) { caught = error; }
  assert.equal(classifySubmissionError(caught).needsNewKey, true);

  globalThis.fetch = async () => new Response(JSON.stringify({ error: { code: "index_commit_failed", message: "Document indexing is temporarily unavailable" }, operation_id: "op-pending", doc_id: 44 }), { status: 503 });
  try { await submitStructuredDocument({}, "key"); } catch (error) { caught = error; }
  assert.equal(classifySubmissionError(caught).kind, "pending");
  assert.equal((caught as SubmissionApiError).operationId, "op-pending");

  globalThis.fetch = async () => new Response(JSON.stringify({ error: { code: "index_commit_failed", message: "This operation failed; use a new idempotency key to start another attempt" } }), { status: 503 });
  try { await submitStructuredDocument({}, "key"); } catch (error) { caught = error; }
  assert.equal(classifySubmissionError(caught).needsNewKey, true);
});
