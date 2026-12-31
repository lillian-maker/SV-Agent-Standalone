import { type ClassValue, clsx } from "clsx";
import { extendTailwindMerge } from "tailwind-merge";

const STUDIO_FONT_SIZE_KEYS = [
  "kpi-xl",
  "kpi-lg",
  "kpi-md",
  "page-title",
  "card-title",
  "section-title",
  "body",
  "body-sm",
  "label",
  "label-sm",
  "caption",
  "badge",
  "micro",
];

// Register custom @theme typography scales under font-size so tailwind-merge never drops
// them as conflicting text-* color utilities (e.g. text-micro + text-primary).
const studioTwMerge = extendTailwindMerge({
  extend: {
    classGroups: {
      "font-size": [{ text: STUDIO_FONT_SIZE_KEYS }],
    },
  },
});

export function cn(...inputs: ClassValue[]) {
  return studioTwMerge(clsx(inputs));
}
