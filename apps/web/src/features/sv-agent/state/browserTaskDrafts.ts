import { PRODUCT_IDENTITY } from "../../../config/productIdentity";

export const TASK_DRAFT_STORAGE_KEY = `${PRODUCT_IDENTITY.slug}.task-drafts/v1`;

const MAX_DRAFTS = 20;

export interface BrowserTaskDraft {
  draft_id: string;
  subject: string;
  decision_question: string;
  updated_at: string;
}

export interface BrowserTaskDraftRead {
  drafts: BrowserTaskDraft[];
  invalidDraftIgnored: boolean;
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function boundedString(value: unknown, maxLength: number): value is string {
  return (
    typeof value === "string" &&
    value.length > 0 &&
    value.length <= maxLength &&
    value === value.trim()
  );
}

function parseDraft(value: unknown): BrowserTaskDraft | null {
  if (!isRecord(value)) return null;
  if (
    !boundedString(value.draft_id, 100) ||
    !boundedString(value.subject, 300) ||
    !boundedString(value.decision_question, 1000) ||
    !boundedString(value.updated_at, 64) ||
    Number.isNaN(Date.parse(value.updated_at))
  ) {
    return null;
  }
  return {
    draft_id: value.draft_id,
    subject: value.subject,
    decision_question: value.decision_question,
    updated_at: value.updated_at,
  };
}

// Only the first MAX_DRAFTS raw entries are inspected, matching the original
// reader contract: valid entries past the cap stay ignored.
function parseEnvelope(
  value: unknown,
): { validDrafts: BrowserTaskDraft[]; totalCount: number } | null {
  if (
    !isRecord(value) ||
    value.schema_version !== "sv-task-drafts/v1" ||
    !Array.isArray(value.drafts)
  ) {
    return null;
  }
  const sliced = value.drafts.slice(0, MAX_DRAFTS);
  const parsed = sliced.map(parseDraft);
  return {
    validDrafts: parsed.filter((draft): draft is BrowserTaskDraft => draft !== null),
    totalCount: value.drafts.length,
  };
}

export function readBrowserTaskDrafts(storage: Storage | null): BrowserTaskDraftRead {
  if (!storage) return { drafts: [], invalidDraftIgnored: false };

  try {
    const serialized = storage.getItem(TASK_DRAFT_STORAGE_KEY);
    if (!serialized) return { drafts: [], invalidDraftIgnored: false };
    const envelope = parseEnvelope(JSON.parse(serialized));
    if (!envelope) return { drafts: [], invalidDraftIgnored: true };
    return {
      drafts: envelope.validDrafts,
      invalidDraftIgnored:
        envelope.totalCount > MAX_DRAFTS ||
        envelope.validDrafts.length < Math.min(envelope.totalCount, MAX_DRAFTS),
    };
  } catch {
    return { drafts: [], invalidDraftIgnored: true };
  }
}

export function readBrowserTaskDraftsFrom(
  getStorage: () => Storage | null,
): BrowserTaskDraftRead {
  try {
    return readBrowserTaskDrafts(getStorage());
  } catch {
    return { drafts: [], invalidDraftIgnored: true };
  }
}

export function removeBrowserTaskDraft(
  storage: Storage | null,
  draftId: string,
): boolean {
  if (!storage) return false;
  try {
    const serialized = storage.getItem(TASK_DRAFT_STORAGE_KEY);
    if (!serialized) return false;
    const value: unknown = JSON.parse(serialized);
    if (
      !isRecord(value) ||
      value.schema_version !== "sv-task-drafts/v1" ||
      !Array.isArray(value.drafts)
    ) {
      return false;
    }
    const remaining = value.drafts.filter(
      (item) => !isRecord(item) || item.draft_id !== draftId,
    );
    if (remaining.length === value.drafts.length) return false;
    const envelope = { schema_version: "sv-task-drafts/v1", drafts: remaining };
    storage.setItem(TASK_DRAFT_STORAGE_KEY, JSON.stringify(envelope));
    return true;
  } catch {
    return false;
  }
}

export function clearUnreadableBrowserDrafts(storage: Storage | null): boolean {
  if (!storage) return false;
  try {
    const serialized = storage.getItem(TASK_DRAFT_STORAGE_KEY);
    if (!serialized) return false;
    let envelope: ReturnType<typeof parseEnvelope>;
    try {
      envelope = parseEnvelope(JSON.parse(serialized));
    } catch {
      storage.removeItem(TASK_DRAFT_STORAGE_KEY);
      return true;
    }
    if (!envelope) {
      storage.removeItem(TASK_DRAFT_STORAGE_KEY);
      return true;
    }
    if (
      envelope.totalCount <= MAX_DRAFTS &&
      envelope.validDrafts.length === envelope.totalCount
    ) {
      return false;
    }
    const cleaned = {
      schema_version: "sv-task-drafts/v1",
      drafts: envelope.validDrafts,
    };
    storage.setItem(TASK_DRAFT_STORAGE_KEY, JSON.stringify(cleaned));
    return true;
  } catch {
    return false;
  }
}
