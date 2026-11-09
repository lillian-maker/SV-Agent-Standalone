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
