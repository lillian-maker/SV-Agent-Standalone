import { describe, expect, it } from "vitest";

import { parseSageDeeplink, toStoreAccessPlanDeeplink } from "../deeplink";
import { loadContractJson } from "../loader";

const DEEPLINK_SCHEMA_FILE = "docs/contracts/schemas/sage-deeplink-uri-v1.schema.json";

describe("sage-deeplink-uri-v1 contract parser", () => {
  it("loads the pinned deeplink schema and enforces metadata limits", () => {
    const schema = loadContractJson<{
      contract_version: string;
      metadata: {
        max_uri_length: number;
        allowed_route_pattern: string;
        forbidden_route_prefixes: string[];
      };
    }>(DEEPLINK_SCHEMA_FILE);

    expect(schema.contract_version).toBe("1.4");
    expect(schema.metadata.max_uri_length).toBe(256);

    for (const prefix of schema.metadata.forbidden_route_prefixes) {
      const result = parseSageDeeplink(`${prefix}sample`);
      expect(result.accepted).toBe(false);
      if (!result.accepted) {
        expect(result.reason_code).toBe("forbidden_legacy_workflows_route");
        expect(result.side_effects).toBe("none");
      }
    }
  });

  it("accepts only canonical sage://store/access-plan?code=AP-YYYYMMDD-XXXX URIs", () => {
    const valid = "sage://store/access-plan?code=AP-20261226-ABCD12";
    const intake = parseSageDeeplink(valid);
    expect(intake).toEqual({
      accepted: true,
      raw_uri: valid,
      plan_code: "AP-20261226-ABCD12",
      length: valid.length,
      side_effects: "intake_ticket_only",
    });

    expect(toStoreAccessPlanDeeplink(valid)).toEqual({
      raw_uri: valid,
      scheme: "sage",
      host: "store",
      path: "/access-plan",
      query: { code: "AP-20261226-ABCD12" },
    });
  });

  it.each([
    ["https://store.example.com/access-plan?code=AP-20261226-ABCD", "unsupported_scheme"],
    ["sage://workbench/run?code=AP-20261226-ABCD", "unsupported_host"],
    ["sage://store/other?code=AP-20261226-ABCD", "unsupported_route"],
    ["sage://workflows/demo", "forbidden_legacy_workflows_route"],
    ["sage://store/workflows/demo", "forbidden_legacy_workflows_route"],
    ["sage://workflow/demo", "forbidden_legacy_workflows_route"],
    ["sage://store/access-plan?code=INVALID", "plan_code_invalid"],
    ["sage://store/access-plan?code=AP-20261226-%41BCD", "plan_code_invalid"],
    ["sage://store/access-plan?code=AP-20261226-ABCD&x=1", "query_parameter_forbidden"],
    ["sage://store/access-plan", "query_parameter_forbidden"],
    ["sage://store/access-plan?code=AP-20261226-ABCD#hash", "malformed_uri"],
    ["sage://store/access-plan?code=AP-20261226-AB%GG", "malformed_uri"],
    [`sage://store/access-plan?code=${"A".repeat(240)}`, "uri_too_long"],
  ] as const)("rejects %s as %s with no side effects", (rawUri, reasonCode) => {
    const result = parseSageDeeplink(rawUri);
    expect(result.accepted).toBe(false);
    if (!result.accepted) {
      expect(result.reason_code).toBe(reasonCode);
      expect(result.side_effects).toBe("none");
    }
    expect(toStoreAccessPlanDeeplink(rawUri)).toBeNull();
  });
});
