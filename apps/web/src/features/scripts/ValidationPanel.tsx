import type { ValidationFinding } from "../../api/client";
import { SHOT_ANCHOR_FIELDS, shotAnchorId } from "./ScriptTimeline";

function target(path: string) {
  const match = path.match(/^shots\[(\d+)]\.([A-Za-z_]+)$/);
  return match && SHOT_ANCHOR_FIELDS.has(match[2]) ? `#${shotAnchorId(Number(match[1]), match[2])}` : undefined;
}

function FindingRow({ finding }: { finding: ValidationFinding }) {
  const href = target(finding.path);
  if (!href) {
    return (
      <div className="finding">
        <span>{finding.rule_id}</span>
        <div><strong>{finding.path}</strong><p>{finding.message}</p></div>
        <small>该路径暂无页面锚点</small>
      </div>
    );
  }
  return (
    <a className="finding" href={href}>
      <span>{finding.rule_id}</span>
      <div><strong>{finding.path}</strong><p>{finding.message}</p></div>
      <span>定位 →</span>
    </a>
  );
}

export function ValidationPanel({ acceptable, findings }: { acceptable: boolean; findings: ValidationFinding[] }) {
  const blocking = findings.filter((finding) => finding.severity === "blocking");
  const nonBlocking = findings.filter((finding) => finding.severity !== "blocking");
  return (
    <section className={`validation-panel ${acceptable ? "validation-ok" : "validation-blocked"}`}>
      <div className="validation-title">
        <div><p className="eyebrow">VALIDATION GATE</p><h2>{acceptable ? "校验通过" : "校验未通过"}</h2></div>
        <strong>{blocking.length} BLOCKING{nonBlocking.length > 0 ? ` · ${nonBlocking.length} NON-BLOCKING` : ""}</strong>
      </div>
      {blocking.map((finding) => <FindingRow key={`${finding.path}-${finding.rule_id}`} finding={finding} />)}
      {nonBlocking.length > 0 && (
        <details className="validation-nonblocking">
          <summary>非阻断提醒 · {nonBlocking.length} 条（不影响校验结论）</summary>
          {nonBlocking.map((finding) => <FindingRow key={`${finding.path}-${finding.rule_id}`} finding={finding} />)}
        </details>
      )}
    </section>
  );
}
