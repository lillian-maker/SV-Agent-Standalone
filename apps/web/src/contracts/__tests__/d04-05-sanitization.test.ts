/// <reference types="node" />
import { existsSync, readdirSync, readFileSync, statSync } from "node:fs";
import path from "node:path";
import { describe, expect, it } from "vitest";
import { getSoulContractsRoot, loadContractJson, REPO_ROOT } from "../loader";

interface D0405Rule {
  rule_id: string;
  severity: "hard_block" | "ui_warning";
  pattern: string;
  flags?: string;
}

interface D0405Contract {
  rules: D0405Rule[];
  clean_samples: Array<{ id: string; sample_text: string }>;
  blocked_samples: Array<{
    id: string;
    sample_text?: string;
    sample_segments?: string[];
    expected_rule_ids: string[];
  }>;
}

interface CompiledRule {
  rule_id: string;
  severity: "hard_block" | "ui_warning";
  regex: RegExp;
}

const CONTRACT_FILE = "docs/contracts/sage-d04-05-seller-sanitization-v1.json";

const EXTRA_NEUTRALITY_RULES: CompiledRule[] = [
  { rule_id: "EXTRA-FACTFRAME", severity: "hard_block", regex: /\bFactFrame\b/gi },
  {
    rule_id: "EXTRA-REVERSE-ENGINEER-MODE",
    severity: "hard_block",
    regex: /\bReverse[-_\s]+Engineer[-_\s]+Mode\b/gi,
  },
  { rule_id: "EXTRA-MOMCOZY", severity: "hard_block", regex: /\bMomcozy\b/gi },
  { rule_id: "EXTRA-MAGPIE", severity: "hard_block", regex: /\bMagpie\b/gi },
  { rule_id: "EXTRA-LUTEOS", severity: "hard_block", regex: /\bluteos\b/gi },
  { rule_id: "EXTRA-OUMOMO", severity: "hard_block", regex: /\boumomo\b/gi },
  {
    rule_id: "EXTRA-CLOUD-POLICY",
    severity: "hard_block",
    regex: /\b(?:QcloudFinanceReadOnlyAccess|DescribeBillSummaryByProduct)\b/g,
  },
  { rule_id: "EXTRA-SV-AGENT-CI", severity: "hard_block", regex: /\bsv-agent\b/gi },
];

function compileSoulRules(contract: D0405Contract): CompiledRule[] {
  return contract.rules.map((rule) => {
    const flags = new Set((rule.flags ?? "").split("").filter(Boolean));
    flags.add("g");
    return {
      rule_id: rule.rule_id,
      severity: rule.severity,
      regex: new RegExp(rule.pattern, [...flags].join("")),
    };
  });
}

function scanText(text: string, rules: CompiledRule[]): Array<{ rule_id: string; severity: string; match: string }> {
  const findings: Array<{ rule_id: string; severity: string; match: string }> = [];
  for (const rule of rules) {
    rule.regex.lastIndex = 0;
    let m: RegExpExecArray | null;
    while ((m = rule.regex.exec(text)) !== null) {
      findings.push({ rule_id: rule.rule_id, severity: rule.severity, match: m[0] });
    }
  }
  return findings;
}

function collectFiles(root: string, exts: Set<string>, skipDirs: Set<string> = new Set()): string[] {
  if (!existsSync(root) || !statSync(root).isDirectory()) {
    return [];
  }
  const out: string[] = [];
  for (const entry of readdirSync(root, { withFileTypes: true })) {
    if (skipDirs.has(entry.name)) continue;
    const full = path.join(root, entry.name);
    if (entry.isDirectory()) {
      out.push(...collectFiles(full, exts, skipDirs));
    } else if (entry.isFile() && exts.has(path.extname(entry.name).toLowerCase())) {
      out.push(full);
    }
  }
  return out;
}

describe("D04-05 seller sanitization contract", () => {
  it("validates pinned clean_samples and blocked_samples dynamically", () => {
    expect(getSoulContractsRoot()).toBeTruthy();
    const contract = loadContractJson(CONTRACT_FILE) as D0405Contract;
    const rules = compileSoulRules(contract);
    expect(rules).toHaveLength(24);

    for (const sample of contract.clean_samples) {
      expect(scanText(sample.sample_text, rules), sample.id).toEqual([]);
    }
    for (const sample of contract.blocked_samples) {
      const text = sample.sample_text ?? (sample.sample_segments ?? []).join("");
      const ids = new Set(scanText(text, rules).map((item) => item.rule_id));
      for (const expectedId of sample.expected_rule_ids) {
        expect(ids.has(expectedId), `${sample.id} should trigger ${expectedId}`).toBe(true);
      }
    }
  });

  it("catches injected forbidden terms and marks MCP as ui_warning", () => {
    const contract = loadContractJson(CONTRACT_FILE) as D0405Contract;
    const rules = [...compileSoulRules(contract), ...EXTRA_NEUTRALITY_RULES];
    const findings = scanText("SV-Agent ST-03 FactFrame Momcozy over MCP", rules);
    const byId = new Map(findings.map((item) => [item.rule_id, item.severity]));
    expect(byId.get("RULE-LEGACY-AGENT-BRAND")).toBe("hard_block");
    expect(byId.get("RULE-STORE-ROUTE-CODE")).toBe("hard_block");
    expect(byId.get("EXTRA-FACTFRAME")).toBe("hard_block");
    expect(byId.get("EXTRA-MOMCOZY")).toBe("hard_block");
    expect(byId.get("RULE-INTERNAL-PROTOCOL-JARGON")).toBe("ui_warning");
  });

  it("finds zero hard_block hits in seller-facing web src and built dist", () => {
    const contract = loadContractJson(CONTRACT_FILE) as D0405Contract;
    const rules = [...compileSoulRules(contract), ...EXTRA_NEUTRALITY_RULES];

    const srcRoot = path.join(REPO_ROOT, "apps/web/src");
    const srcFiles = collectFiles(
      srcRoot,
      new Set([".ts", ".tsx", ".css"]),
      new Set(["__tests__", "contracts", "test"]),
    );
    expect(srcFiles.length).toBeGreaterThan(0);

    const hits: string[] = [];
    // Internal ES import paths under features/sv-agent/ are stripped by Vite and
    // retained intentionally (M2-5 design §1.3). Built dist/ is scanned with zero exclusions.
    const internalImportPathRe =
      /^\s*(?:import\s+|from\s+|}\s*from\s+)["']\.\.\/features\/sv-agent\//;
    for (const file of srcFiles) {
      const content = readFileSync(file, "utf8")
        .split(/\r?\n/)
        .filter((line) => !internalImportPathRe.test(line))
        .join("\n");
      for (const finding of scanText(content, rules)) {
        if (finding.severity === "hard_block") {
          hits.push(`${path.relative(REPO_ROOT, file)}: ${finding.rule_id} (${finding.match})`);
        }
      }
    }

    const distRoot = path.join(REPO_ROOT, "apps/web/dist");
    if (existsSync(distRoot)) {
      const distFiles = collectFiles(
        distRoot,
        new Set([".html", ".js", ".mjs", ".css", ".json", ".svg", ".txt", ".webmanifest"]),
      );
      expect(distFiles.length).toBeGreaterThan(0);
      for (const file of distFiles) {
        const content = readFileSync(file, "utf8");
        for (const finding of scanText(content, rules)) {
          if (finding.severity === "hard_block") {
            hits.push(`${path.relative(REPO_ROOT, file)}: ${finding.rule_id} (${finding.match})`);
          }
        }
      }
    }

    expect(hits).toEqual([]);
  });
});
