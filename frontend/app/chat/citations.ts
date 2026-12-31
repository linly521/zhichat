import { Citation, Message } from "./types/chat.types";

function citation(source: string, page?: number): Citation {
  return {
    id: JSON.stringify([source, page ?? null]), source,
    ...(page !== undefined ? { page } : {}), referenced: false,
  };
}

function parseLabel(label: string): Citation | null {
  const match = /^(.*?)(?:[，,]\s*第\s*([1-9]\d*)\s*页)?$/.exec(label.trim());
  if (!match || !match[1].trim()) return null;
  // Bare prose in square brackets is not a source reference. Source names with
  // a page marker are accepted even when they have no filename extension.
  if (!match[2] && !/\.[\w\u4e00-\u9fff]{1,12}$/.test(match[1].trim())) return null;
  const page = match[2] ? Number(match[2]) : undefined;
  if (page !== undefined && !Number.isSafeInteger(page)) return null;
  return citation(match[1].trim(), page);
}

function merge(existing: Citation | undefined, incoming: Citation): Citation {
  if (!existing) return incoming;
  const excerpts = new Set([existing.excerpt, incoming.excerpt]
    .filter((value): value is string => !!value).flatMap((value) => value.split(/\n{2,}/)));
  return {
    ...existing, referenced: existing.referenced || incoming.referenced,
    ...(excerpts.size ? { excerpt: Array.from(excerpts).join("\n\n") } : {}),
  };
}

/** Only result text immediately following an actual handbook header is evidence. */
export function parseHandbookResult(result: string): Citation[] {
  const headers = Array.from(result.matchAll(/^[ \t]*\[([^\]\r\n]+)\][ \t]*\r?\n/gm))
    .flatMap((match) => {
      const entry = parseLabel(match[1]);
      return entry ? [{ match, entry }] : [];
    });
  const found = new Map<string, Citation>();
  headers.forEach((header, index) => {
    const { match, entry } = header;
    const excerpt = result.slice((match.index || 0) + match[0].length,
      headers[index + 1]?.match.index ?? result.length).trim();
    if (excerpt) entry.excerpt = excerpt;
    found.set(entry.id, merge(found.get(entry.id), entry));
  });
  return Array.from(found.values());
}

/** References alone never supply an excerpt: only retrieval results can. */
export function extractAnswerCitations(answer: string): Citation[] {
  const found = new Map<string, Citation>();
  for (const match of Array.from(answer.matchAll(/\[([^\]\r\n]+)\]/g))) {
    const entry = parseLabel(match[1]);
    if (entry) found.set(entry.id, { ...entry, referenced: true });
  }
  return Array.from(found.values());
}

export function getMessageCitations(message: Message): Citation[] {
  const found = new Map<string, Citation>();
  for (const call of message.toolCall?.calls || []) {
    if (call.name !== "search_handbook" || typeof call.result !== "string") continue;
    for (const entry of parseHandbookResult(call.result)) {
      found.set(entry.id, merge(found.get(entry.id), entry));
    }
  }
  for (const entry of extractAnswerCitations(message.content)) {
    found.set(entry.id, merge(found.get(entry.id), entry));
  }
  return Array.from(found.values());
}
