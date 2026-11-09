import type { ScriptShot } from "../../api/client";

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

export function ScriptTimeline({ shots }: { shots: ScriptShot[] }) {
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
            <div className="fact-chips" id={shotAnchorId(index, "supported_fact_ids")}>{shot.supported_fact_ids.map((id) => <code key={id}>fact:{id.slice(0, 8)}</code>)}</div>
          </div>
        </article>
      ))}
    </div>
  );
}
