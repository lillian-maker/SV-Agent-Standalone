/// <reference types="node" />
import { createHash } from "node:crypto";
import { existsSync, readFileSync, statSync } from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

export interface PinnedContractEntry {
  file: string;
  kind: string;
  contract_version: string;
  sha256: string;
  schema_ref?: string;
}

export interface ConsumerContractsPin {
  pin_format: string;
  contract_epoch: string;
  pin_state: string;
  soul_repo: string;
  soul_commit: string | null;
  soul_pin_sha256: string;
  compatibility_matrix_ref: string;
  generated_at: string;
  contracts: PinnedContractEntry[];
}

export class ContractRootError extends Error {
  constructor(message: string) {
    super(message);
    this.name = "ContractRootError";
  }
}

const MODULE_DIR = path.dirname(fileURLToPath(import.meta.url));
export const REPO_ROOT = path.resolve(MODULE_DIR, "../../../..");
export const PIN_PATH = path.join(REPO_ROOT, "contracts-pin.json");
export const SOUL_PIN_REL = "docs/contracts/contracts-pin.json";

const TRUTHY = new Set(["1", "true", "yes"]);

export function sha256Hex(data: Buffer | string): string {
  return createHash("sha256").update(data).digest("hex");
}

export function isContractsRequired(): boolean {
  const raw = (process.env.SAGE_REQUIRE_CONTRACTS ?? "").trim().toLowerCase();
  return TRUTHY.has(raw);
}

export function loadConsumerPin(pinPath: string = PIN_PATH): ConsumerContractsPin {
  if (!existsSync(pinPath)) {
    throw new ContractRootError(`Consumer contracts pin missing: ${pinPath}`);
  }
  const parsed: unknown = JSON.parse(readFileSync(pinPath, "utf8"));
  if (!parsed || typeof parsed !== "object" || Array.isArray(parsed)) {
    throw new ContractRootError(`Consumer contracts pin must be a JSON object: ${pinPath}`);
  }
  return parsed as ConsumerContractsPin;
}

function missingRootMessage(detail: string): string {
  return [
    detail,
    "Point SOUL_CONTRACTS_ROOT to the Sage-Native-soul repository root (the directory containing docs/contracts/contracts-pin.json):",
    '  export SOUL_CONTRACTS_ROOT="/path/to/Sage-Native-soul"',
    "  export SAGE_REQUIRE_CONTRACTS=1",
    "See docs/development/testing.md for details. Contract tests fail closed instead of skipping.",
  ].join("\n");
}

export function getSoulContractsRoot(): string {
  const raw = (process.env.SOUL_CONTRACTS_ROOT ?? "").trim();
  if (!raw) {
    throw new ContractRootError(missingRootMessage("SOUL_CONTRACTS_ROOT is not set."));
  }
  const root = path.resolve(raw);
  if (!existsSync(root) || !statSync(root).isDirectory()) {
    throw new ContractRootError(
      missingRootMessage(`SOUL_CONTRACTS_ROOT does not exist or is not a directory: ${root}`),
    );
  }
  const soulPinPath = path.join(root, SOUL_PIN_REL);
  if (!existsSync(soulPinPath) || !statSync(soulPinPath).isFile()) {
    throw new ContractRootError(
      missingRootMessage(`SOUL_CONTRACTS_ROOT is missing ${SOUL_PIN_REL}: ${soulPinPath}`),
    );
  }
  return root;
}

function getPinnedIndex(pinPath: string = PIN_PATH): Map<string, PinnedContractEntry> {
  const pin = loadConsumerPin(pinPath);
  if (!Array.isArray(pin.contracts)) {
    throw new ContractRootError(`Invalid contracts[] list in ${pinPath}`);
  }
  const index = new Map<string, PinnedContractEntry>();
  for (const row of pin.contracts) {
    if (!row || typeof row.file !== "string") {
      throw new ContractRootError(`Malformed contract entry in ${pinPath}`);
    }
    if (index.has(row.file)) {
      throw new ContractRootError(`Duplicate pinned contract entry: ${row.file}`);
    }
    index.set(row.file, row);
  }
  return index;
}

export function listPinnedContracts(
  kind?: string,
  pinPath: string = PIN_PATH,
): PinnedContractEntry[] {
  const pin = loadConsumerPin(pinPath);
  if (!Array.isArray(pin.contracts)) {
    throw new ContractRootError(`Invalid contracts[] list in ${pinPath}`);
  }
  if (!kind) {
    return pin.contracts.map((row) => ({ ...row }));
  }
  return pin.contracts.filter((row) => row.kind === kind).map((row) => ({ ...row }));
}

export function resolveContractPath(
  relativeFile: string,
  options?: { soulRoot?: string; pinPath?: string; verifyHash?: boolean },
): string {
  const pinPath = options?.pinPath ?? PIN_PATH;
  const verifyHash = options?.verifyHash ?? true;
  const index = getPinnedIndex(pinPath);
  const entry = index.get(relativeFile);
  if (!entry) {
    throw new ContractRootError(`Contract path is not in ${path.basename(pinPath)}: ${relativeFile}`);
  }
  const root = path.resolve(options?.soulRoot ?? getSoulContractsRoot());
  const target = path.resolve(root, relativeFile);
  const relativeCheck = path.relative(root, target);
  if (relativeCheck.startsWith("..") || path.isAbsolute(relativeCheck)) {
    throw new ContractRootError(`Contract path escapes SOUL_CONTRACTS_ROOT: ${relativeFile}`);
  }
  if (!existsSync(target) || !statSync(target).isFile()) {
    throw new ContractRootError(`Missing pinned contract file: ${target}`);
  }
  if (verifyHash) {
    const actual = sha256Hex(readFileSync(target));
    if (actual !== entry.sha256) {
      throw new ContractRootError(
        `Contract hash mismatch for ${relativeFile}: expected=${entry.sha256} actual=${actual}`,
      );
    }
  }
  return target;
}

export function loadContractText(
  relativeFile: string,
  options?: { soulRoot?: string; pinPath?: string },
): string {
  return readFileSync(
    resolveContractPath(relativeFile, { ...options, verifyHash: true }),
    "utf8",
  );
}

export function loadContractJson<T = unknown>(
  relativeFile: string,
  options?: { soulRoot?: string; pinPath?: string },
): T {
  const raw = loadContractText(relativeFile, options);
  try {
    return JSON.parse(raw) as T;
  } catch (error) {
    const detail = error instanceof Error ? error.message : String(error);
    throw new ContractRootError(`Invalid JSON in contract ${relativeFile}: ${detail}`);
  }
}
