import { readFileSync } from "node:fs";
import path from "node:path";

import { describe, expect, it } from "vitest";

import {
  ContractRootError,
  SOUL_PIN_REL,
  getSoulContractsRoot,
  listPinnedContracts,
  loadConsumerPin,
  loadContractJson,
  loadContractText,
  sha256Hex,
} from "../loader";

const EXPECTED_SOUL_COMMIT = "04204b9a39e9e3765475455989b1aaaade283d67";
const EXPECTED_CONTRACT_COUNT = 44;
const EXPECTED_SCHEMA_COUNT = 22;
const SHA64_RE = /^[0-9a-f]{64}$/;

function collectLocalRefs(node: unknown, out: string[] = []): string[] {
  if (Array.isArray(node)) {
    for (const item of node) {
      collectLocalRefs(item, out);
    }
    return out;
  }
  if (node && typeof node === "object") {
    for (const [key, value] of Object.entries(node)) {
      if (key === "$ref" && typeof value === "string") {
        out.push(value);
      } else {
        collectLocalRefs(value, out);
      }
    }
  }
  return out;
}

function resolveJsonPointer(doc: Record<string, unknown>, pointer: string): unknown {
  const parts = pointer
    .slice(2)
    .split("/")
    .filter(Boolean)
    .map((part) => part.replace(/~1/g, "/").replace(/~0/g, "~"));
  let current: unknown = doc;
  for (const part of parts) {
    if (!current || typeof current !== "object" || !(part in current)) {
      return undefined;
    }
    current = (current as Record<string, unknown>)[part];
  }
  return current;
}

describe("Sage Epoch 1.4 consumer contracts pin", () => {
  it("matches pinned metadata and exact 44-file set", () => {
    const pin = loadConsumerPin();
    expect(pin.pin_format).toBe("sage-contracts-pin-v1.1");
    expect(pin.contract_epoch).toBe("1.4");
    expect(pin.pin_state).toBe("pinned");
    expect("soul_base_commit" in pin).toBe(false);
    expect(pin.soul_commit).toBe(EXPECTED_SOUL_COMMIT);
    expect(pin.contracts).toHaveLength(EXPECTED_CONTRACT_COUNT);

    const seen = new Set<string>();
    for (const row of pin.contracts) {
      expect(seen.has(row.file)).toBe(false);
      seen.add(row.file);
      expect(row.sha256).toMatch(SHA64_RE);
    }

    const soulRoot = getSoulContractsRoot();
    const soulPinRaw = readFileSync(path.join(soulRoot, SOUL_PIN_REL));
    expect(pin.soul_pin_sha256).toBe(sha256Hex(soulPinRaw));

    const soulPin = JSON.parse(soulPinRaw.toString("utf8")) as {
      contracts: Array<{ file: string }>;
    };
    expect([...seen].sort()).toEqual(soulPin.contracts.map((r) => r.file).sort());
  });

  it("loads all 44 pinned contract files with matching SHA-256 hashes", () => {
    const soulRoot = getSoulContractsRoot();
    const rows = listPinnedContracts();
    expect(rows).toHaveLength(EXPECTED_CONTRACT_COUNT);

    for (const row of rows) {
      if (row.file.endsWith(".json")) {
        const parsed = loadContractJson(row.file, { soulRoot });
        expect(parsed && typeof parsed === "object" && !Array.isArray(parsed)).toBe(true);
      } else {
        const text = loadContractText(row.file, { soulRoot });
        expect(text.trim().length).toBeGreaterThan(0);
      }
    }
  });

  it("verifies all 22 schemas use Draft 2020-12, unique $id, and resolvable local $refs", () => {
    const soulRoot = getSoulContractsRoot();
    const schemas = listPinnedContracts("schema");
    expect(schemas).toHaveLength(EXPECTED_SCHEMA_COUNT);

    const ids = new Set<string>();
    for (const row of schemas) {
      const schema = loadContractJson<Record<string, unknown>>(row.file, { soulRoot });
      expect(schema.$schema, row.file).toBe("https://json-schema.org/draft/2020-12/schema");
      expect(typeof schema.$id, row.file).toBe("string");
      expect(String(schema.$id).startsWith("urn:sage:contracts:"), row.file).toBe(true);
      expect(ids.has(String(schema.$id)), `duplicate $id in ${row.file}`).toBe(false);
      ids.add(String(schema.$id));

      for (const ref of collectLocalRefs(schema)) {
        expect(ref.startsWith("#/"), `${row.file}: non-local $ref ${ref}`).toBe(true);
        expect(resolveJsonPointer(schema, ref), `${row.file}: unresolved $ref ${ref}`).toBeDefined();
      }
    }
  });

  it("fails closed instead of skipping when SOUL_CONTRACTS_ROOT is unset", () => {
    const prevRequire = process.env.SAGE_REQUIRE_CONTRACTS;
    const prevRoot = process.env.SOUL_CONTRACTS_ROOT;
    try {
      process.env.SAGE_REQUIRE_CONTRACTS = "1";
      delete process.env.SOUL_CONTRACTS_ROOT;
      expect(() => getSoulContractsRoot()).toThrow(ContractRootError);
      expect(() => getSoulContractsRoot()).toThrow("SOUL_CONTRACTS_ROOT is not set");
    } finally {
      if (prevRequire === undefined) delete process.env.SAGE_REQUIRE_CONTRACTS;
      else process.env.SAGE_REQUIRE_CONTRACTS = prevRequire;
      if (prevRoot === undefined) delete process.env.SOUL_CONTRACTS_ROOT;
      else process.env.SOUL_CONTRACTS_ROOT = prevRoot;
    }
  });
});
