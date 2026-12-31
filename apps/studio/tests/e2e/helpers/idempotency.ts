import { expect, type Page } from "../fixtures";

export interface IdempotentPostRule {
  label: string;
  pattern: RegExp;
  skipWhenDryRun?: boolean;
}

export function installIdempotencyKeyAuditor(page: Page, rules: IdempotentPostRule[]) {
  const seenLabels = new Set<string>();
  const missingKeys: string[] = [];

  page.on("request", (req) => {
    if (req.method().toUpperCase() !== "POST") return;
    let pathname = "";
    try {
      pathname = new URL(req.url()).pathname;
    } catch {
      return;
    }
    const rule = rules.find((r) => r.pattern.test(pathname));
    if (!rule) return;

    if (rule.skipWhenDryRun) {
      try {
        const body = req.postDataJSON() as { dry_run?: boolean } | null;
        if (body?.dry_run === true) return;
      } catch {
        // non-JSON body still checked for key
      }
    }

    seenLabels.add(rule.label);
    const key = req.headers()["idempotency-key"];
    if (!key || !key.trim()) {
      missingKeys.push(`${rule.label} (${pathname})`);
    }
  });

  return {
    assertAllObservedWithKeys(expectedLabels: string[]) {
      expect(missingKeys, "Idempotent POST requests missing Idempotency-Key").toEqual([]);
      for (const label of expectedLabels) {
        expect(seenLabels.has(label), `Expected idempotent POST not observed: ${label}`).toBe(
          true,
        );
      }
    },
    assertNoMissingKeys() {
      expect(missingKeys, "Idempotent POST requests missing Idempotency-Key").toEqual([]);
    },
  };
}
