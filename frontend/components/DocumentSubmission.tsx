"use client";

import { useRef, useState } from "react";
import { classifySubmissionError, SubmissionApiError, submitStructuredDocument, submitTextDocument } from "@/lib/api";
import { documentPayloadFromJsonFile } from "@/lib/document-file";

type Format = "structured" | "text";
interface Attempt {
  format: Format;
  payload: unknown;
  key: string;
  fingerprint: string;
  title: string;
}
interface Feedback {
  kind: "indexed" | "duplicate" | "pending" | "error";
  message: string;
  receipt?: Awaited<ReturnType<typeof submitStructuredDocument>>;
  attempt?: Attempt;
  errorKind?: "validation" | "conflict" | "server";
  field?: string;
  retrySame?: boolean;
  needsNewKey?: boolean;
  title?: string;
  operationId?: string;
  docId?: number;
}

function createIdempotencyKey(): string {
  if (typeof crypto.randomUUID === "function") return crypto.randomUUID();
  const values = crypto.getRandomValues(new Uint8Array(16));
  return Array.from(values, (value) => value.toString(16).padStart(2, "0")).join("");
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

export default function DocumentSubmission({ onBack, onSearchSubmitted }: {
  onBack: () => void;
  onSearchSubmitted: (title: string) => void;
}) {
  const [format, setFormat] = useState<Format>("structured");
  const [jsonText, setJsonText] = useState("");
  const [title, setTitle] = useState("");
  const [text, setText] = useState("");
  const [tags, setTags] = useState("");
  const [submitting, setSubmitting] = useState(false);
  const [feedback, setFeedback] = useState<Feedback | null>(null);
  const currentAttempt = useRef<Attempt | null>(null);
  const pending = feedback?.kind === "pending";

  const importFile = async (event: React.ChangeEvent<HTMLInputElement>) => {
    const file = event.currentTarget.files?.[0];
    event.currentTarget.value = "";
    if (!file) return;
    const extension = file.name.split(".").pop()?.toLowerCase();
    try {
      const contents = await file.text();
      if (format === "structured") {
        if (extension !== "json") {
          throw new Error("Choose a JSON file containing one document object.");
        }
        setJsonText(JSON.stringify(documentPayloadFromJsonFile(contents), null, 2));
      } else {
        if (extension !== "txt") throw new Error("Choose a plain-text .txt file.");
        setText(contents);
        setTitle(file.name.replace(/\.txt$/i, "").trim());
      }
      currentAttempt.current = null;
      setFeedback(null);
    } catch (error) {
      setFeedback({
        kind: "error",
        errorKind: "validation",
        message: error instanceof Error ? error.message : "The selected file could not be read.",
      });
    }
  };

  const sendAttempt = async (attempt: Attempt, forceNewKey = false) => {
    const actualAttempt = forceNewKey ? { ...attempt, key: createIdempotencyKey() } : attempt;
    currentAttempt.current = actualAttempt;
    setSubmitting(true);
    setFeedback(null);
    try {
      const receipt = actualAttempt.format === "structured"
        ? await submitStructuredDocument(actualAttempt.payload, actualAttempt.key)
        : await submitTextDocument(actualAttempt.payload, actualAttempt.key);
      if (receipt.http_status === 202) {
        setFeedback({
          kind: "pending",
          message: "The document is accepted but indexing is still pending. Retry this same submission to continue safely.",
          receipt,
          attempt: actualAttempt,
          title: actualAttempt.title,
        });
      } else if (receipt.status === "duplicate" || receipt.duplicate === true) {
        setFeedback({ kind: "duplicate", message: "This document already exists; the existing document was kept.", receipt, title: actualAttempt.title });
      } else {
        setFeedback({
          kind: "indexed",
          message: receipt.http_status === 200 ? "This submission was already completed." : "Document indexed successfully.",
          receipt,
          title: actualAttempt.title,
        });
      }
    } catch (error) {
      if (error instanceof Error && error.name === "AbortError") return;
      const classified = classifySubmissionError(error);
      if (classified.kind === "pending") {
        setFeedback({
          kind: "pending", message: classified.message, attempt: actualAttempt, title: actualAttempt.title,
          operationId: error instanceof SubmissionApiError ? error.operationId : undefined,
          docId: error instanceof SubmissionApiError ? error.docId : undefined,
        });
      } else {
        setFeedback({
          kind: "error",
          errorKind: classified.kind,
          message: classified.message,
          field: classified.field,
          retrySame: classified.canRetrySame,
          needsNewKey: classified.needsNewKey,
          attempt: actualAttempt,
          title: actualAttempt.title,
          operationId: error instanceof SubmissionApiError ? error.operationId : undefined,
          docId: error instanceof SubmissionApiError ? error.docId : undefined,
        });
      }
    } finally {
      setSubmitting(false);
    }
  };

  const submit = async (event: React.FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    let payload: unknown;
    let submittedTitle = "";
    if (format === "structured") {
      try {
        payload = JSON.parse(jsonText) as unknown;
      } catch {
        setFeedback({ kind: "error", errorKind: "validation", message: "Enter valid JSON before submitting." });
        return;
      }
      if (isRecord(payload) && typeof payload.title === "string") submittedTitle = payload.title.trim();
    } else {
      payload = { title, text, tags: tags.split(",").map((tag) => tag.trim()).filter(Boolean) };
      submittedTitle = title.trim();
    }
    const fingerprint = `${format}:${JSON.stringify(payload)}`;
    const previous = currentAttempt.current;
    const attempt = previous?.fingerprint === fingerprint
      ? previous
      : { format, payload, key: createIdempotencyKey(), fingerprint, title: submittedTitle };
    await sendAttempt(attempt);
  };

  const clearFeedback = () => {
    if (!pending) setFeedback(null);
  };

  return (
    <main className="min-h-screen px-4 py-8 md:px-6">
      <div className="mx-auto max-w-[760px]">
        <button type="button" onClick={onBack} className="mb-6 rounded-sm text-label text-accent hover:underline">← Back to search</button>
        <h1 className="text-heading">Submit a document</h1>
        <p className="mt-2 text-body text-secondary">Add one document to the searchable collection. The server validates and indexes it.</p>

        <div className="mt-6 inline-flex rounded-md border border-border bg-subtle p-0.5" role="group" aria-label="Submission format">
          <button type="button" disabled={pending || submitting} aria-pressed={format === "structured"} onClick={() => { setFormat("structured"); clearFeedback(); }} className={`rounded-sm border px-3 py-1.5 text-label ${format === "structured" ? "border-border bg-page text-primary" : "border-transparent text-secondary"}`}>Structured JSON</button>
          <button type="button" disabled={pending || submitting} aria-pressed={format === "text"} onClick={() => { setFormat("text"); clearFeedback(); }} className={`rounded-sm border px-3 py-1.5 text-label ${format === "text" ? "border-border bg-page text-primary" : "border-transparent text-secondary"}`}>Plain text</button>
        </div>

        <label className="mt-4 block text-label text-primary">
          Import a {format === "structured" ? "JSON" : "plain-text"} file
          <input
            type="file"
            accept={format === "structured" ? ".json,application/json" : ".txt,text/plain"}
            onChange={importFile}
            disabled={pending || submitting}
            className="mt-2 block w-full text-caption text-secondary file:mr-3 file:rounded-md file:border file:border-border-strong file:bg-page file:px-3 file:py-2 file:text-label file:text-primary"
          />
          <span className="mt-1 block text-caption text-secondary">
            {format === "structured"
              ? "Choose one JSON document object. Review it below before submitting."
              : "The file name becomes the title. Review its text below before submitting."}
          </span>
        </label>

        <form onSubmit={submit} className="mt-5 space-y-4">
          {format === "structured" ? (
            <label className="block text-label text-primary">
              JSON document
              <textarea value={jsonText} onChange={(event) => { setJsonText(event.target.value); clearFeedback(); }} disabled={pending || submitting} rows={14} spellCheck={false} placeholder={'{\n  "title": "A concise title",\n  "body": "Document content",\n  "tags": ["example"]\n}'} className="mt-2 block w-full rounded-lg border border-border-strong bg-page p-3 font-mono text-caption text-primary outline-none focus:border-accent focus:ring-1 focus:ring-accent disabled:bg-subtle" />
              <span className="mt-2 block text-caption text-secondary">Send one JSON object with the backend-supported fields. The app adds an idempotency key for safe retries.</span>
            </label>
          ) : (
            <>
              <label className="block text-label text-primary">Title
                <input value={title} onChange={(event) => { setTitle(event.target.value); clearFeedback(); }} disabled={pending || submitting} className="mt-2 block w-full rounded-lg border border-border-strong bg-page px-3 py-2 text-body text-primary outline-none focus:border-accent focus:ring-1 focus:ring-accent disabled:bg-subtle" />
              </label>
              <label className="block text-label text-primary">Plain-text content
                <textarea value={text} onChange={(event) => { setText(event.target.value); clearFeedback(); }} disabled={pending || submitting} rows={8} className="mt-2 block w-full rounded-lg border border-border-strong bg-page p-3 text-body text-primary outline-none focus:border-accent focus:ring-1 focus:ring-accent disabled:bg-subtle" />
              </label>
              <label className="block text-label text-primary">Tags <span className="font-normal text-secondary">(comma separated, optional)</span>
                <input value={tags} onChange={(event) => { setTags(event.target.value); clearFeedback(); }} disabled={pending || submitting} className="mt-2 block w-full rounded-lg border border-border-strong bg-page px-3 py-2 text-body text-primary outline-none focus:border-accent focus:ring-1 focus:ring-accent disabled:bg-subtle" />
              </label>
              <p className="text-caption text-secondary">The app sends this as a JSON envelope with a <code>text</code> field.</p>
            </>
          )}

          {!pending && (
            <button type="submit" disabled={submitting} className="rounded-md bg-accent px-4 py-2 text-label text-white hover:bg-accent-hover disabled:cursor-wait disabled:opacity-60">
              {submitting ? "Submitting…" : "Submit document"}
            </button>
          )}
          {submitting && <p role="status" className="text-body text-secondary">Submitting document…</p>}
        </form>

        {feedback && (
          <section role={feedback.kind === "error" ? "alert" : "status"} className="mt-6 rounded-lg border border-border bg-subtle p-4 text-body text-primary">
            <h2 className="font-semibold">
              {feedback.kind === "indexed" ? "Indexed" : feedback.kind === "duplicate" ? "Duplicate" : feedback.kind === "pending" ? "Pending" : feedback.errorKind === "validation" ? "Validation error" : feedback.errorKind === "conflict" ? "Conflict" : "Submission error"}
            </h2>
            <p className="mt-1">{feedback.message}</p>
            {feedback.field && <p className="mt-1 text-caption text-secondary">Field: {feedback.field}</p>}
            {(feedback.receipt?.doc_id || feedback.docId) && <p className="mt-2 text-caption text-secondary">Document ID: {feedback.receipt?.doc_id ?? feedback.docId}</p>}
            {(feedback.receipt?.operation_id || feedback.operationId) && <p className="mt-1 text-caption text-secondary">Operation: {feedback.receipt?.operation_id ?? feedback.operationId}</p>}
            {feedback.receipt?.search_visibility && (
              <ul className="mt-3 space-y-1 text-caption text-secondary" aria-label="Search visibility">
                {Object.entries(feedback.receipt.search_visibility).map(([surface, status]) => typeof status === "string" && (
                  <li key={surface}>{surface}: {status}</li>
                ))}
              </ul>
            )}
            {feedback.kind === "pending" && feedback.attempt && (
              <button type="button" disabled={submitting} onClick={() => void sendAttempt(feedback.attempt!)} className="mt-3 rounded-sm text-label text-accent hover:underline disabled:opacity-60">Retry same submission</button>
            )}
            {feedback.kind === "error" && feedback.attempt && feedback.retrySame && (
              <button type="button" disabled={submitting} onClick={() => void sendAttempt(feedback.attempt!)} className="mt-3 rounded-sm text-label text-accent hover:underline disabled:opacity-60">Retry same submission</button>
            )}
            {feedback.kind === "error" && feedback.attempt && feedback.needsNewKey && (
              <button type="button" disabled={submitting} onClick={() => void sendAttempt(feedback.attempt!, true)} className="mt-3 rounded-sm text-label text-accent hover:underline disabled:opacity-60">Start a new attempt</button>
            )}
            {(feedback.kind === "indexed" || feedback.kind === "duplicate") && (
              <div className="mt-4 flex flex-wrap gap-4">
                <button type="button" onClick={onBack} className="rounded-sm text-label text-accent hover:underline">Return to search</button>
                {feedback.title && <button type="button" onClick={() => onSearchSubmitted(feedback.title!)} className="rounded-sm text-label text-accent hover:underline">Search this title</button>}
              </div>
            )}
          </section>
        )}
        <p className="mt-6 text-caption text-secondary">Imported files are read in this browser and submitted as one document. The backend enforces content limits and validation; batch import is not supported.</p>
      </div>
    </main>
  );
}
