import type { ScriptResource, ScriptShot } from "../../api/client";

// Fields whose anchor id is rendered for every shot; ValidationPanel only offers
// 定位 links for these. promotion stays out because its row is conditional.
export const SHOT_ANCHOR_FIELDS: ReadonlySet<string> = new Set([
  "voiceover",
  "visual",
  "action",
  "caption",
  "acceptance_shot",
  "supported_fact_ids",
]);

export function shotAnchorId(index: number, field: string) {
  return `shot-${index}-${field}`;
}

type TimelineFact = ScriptResource["fact_contract"]["selected"][number];

function FactChip({ factId, facts }: { factId: string; facts?: TimelineFact[] }) {
  if (!facts) return <code>fact:{factId.slice(0, 8)}</code>;
  const fact = facts.find((item) => item.id === factId);
  if (!fact) return <code>fact:{factId.slice(0, 8)} <small>未加载</small></code>;
  const claim = fact.claim.length > 20 ? `${fact.claim.slice(0, 20)}…` : fact.claim;
  return <code title={`${fact.claim} (${fact.id})`}>{claim}</code>;
}

export function ScriptTimeline({ shots, facts }: { shots: ScriptShot[]; facts?: TimelineFact[] }) {
  return (
    <div className="timeline">
      {shots.map((shot, index) => (
        <article className="shot" key={`${shot.start_seconds}-${shot.end_seconds}`}>
          <div className="shot-time"><strong>{shot.start_seconds.toFixed(1)}s</strong><span>→ {shot.end_seconds.toFixed(1)}s</span></div>
          <div className="shot-body">
            <span className="phase-label">{shot.phase_key}</span>
            <h3 id={shotAnchorId(index, "voiceover")}>{shot.voiceover}</h3>
            <dl>
              <div><dt>画面</dt><dd id={shotAnchorId(index, "visual")}>{shot.visual}</dd></div>
              <div><dt>动作</dt><dd id={shotAnchorId(index, "action")}>{shot.action}</dd></div>
              <div><dt>字幕</dt><dd id={shotAnchorId(index, "caption")}>{shot.caption || "—"}</dd></div>
              {shot.promotion && <div><dt>最终 CTA 优惠</dt><dd id={shotAnchorId(index, "promotion")}>{shot.promotion.text}</dd></div>}
              <div><dt>验收镜头</dt><dd id={shotAnchorId(index, "acceptance_shot")}>{shot.acceptance_shot}</dd></div>
            </dl>
            <div className="fact-chips" id={shotAnchorId(index, "supported_fact_ids")}>{shot.supported_fact_ids.map((id) => <FactChip key={id} factId={id} facts={facts} />)}</div>
          </div>
        </article>
      ))}
    </div>
  );
}
