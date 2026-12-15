function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function firstDefined(record: Record<string, unknown>, ...keys: string[]): unknown {
  for (const key of keys) {
    if (record[key] !== undefined) return record[key];
  }
  return undefined;
}

/** Convert one Stack Exchange or processed CodeAtlas JSON record to the API shape. */
export function documentPayloadFromJsonFile(contents: string): Record<string, unknown> {
  let value: unknown;
  try {
    value = JSON.parse(contents) as unknown;
  } catch {
    throw new Error("The selected file is not valid JSON.");
  }
  if (!isRecord(value)) throw new Error("Choose a JSON file containing one document object.");

  const title = firstDefined(value, "title", "Title");
  const body = firstDefined(value, "body", "Body", "text", "Text");
  if (typeof title !== "string" || typeof body !== "string") {
    throw new Error("The JSON document must include a title and body.");
  }

  const rawTags = firstDefined(value, "tags", "Tags");
  const tags = Array.isArray(rawTags)
    ? rawTags
    : typeof rawTags === "string"
      ? [...rawTags.matchAll(/<([^<>]+)>/g)].map((match) => match[1])
      : [];
  if (tags.some((tag) => typeof tag !== "string")) {
    throw new Error("Document tags must be strings.");
  }

  const sourceMetadata = isRecord(value.metadata) ? value.metadata : {};
  const metadata: Record<string, unknown> = {};
  const fields = [
    ["score", "score", "Score"],
    ["view_count", "view_count", "ViewCount"],
    ["creation_date", "creation_date", "CreationDate"],
    ["accepted_answer_id", "accepted_answer_id", "AcceptedAnswerId"],
  ] as const;
  for (const [target, ...keys] of fields) {
    let supplied = firstDefined(sourceMetadata, target) ?? firstDefined(value, ...keys);
    if (target === "creation_date" && typeof supplied === "string" &&
        /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?$/.test(supplied)) {
      // Stack Exchange dump timestamps are UTC but omit the RFC 3339 suffix.
      supplied += "Z";
    }
    if (supplied !== undefined && supplied !== null) metadata[target] = supplied;
  }

  return {
    title,
    body,
    tags,
    ...(Object.keys(metadata).length > 0 ? { metadata } : {}),
  };
}
