import type { StudioProjectListOutput } from "../../../api/types";

export type StudioProjectItem = StudioProjectListOutput["items"][number];

const scrollPositions = new Map<string, number>();

export function saveProjectListScroll(key: string, scrollY: number): void {
  scrollPositions.set(key, scrollY);
}

export function readProjectListScroll(key: string): number {
  return scrollPositions.get(key) ?? 0;
}

export function resetProjectListScrollForTests(): void {
  scrollPositions.clear();
}

export function dedupeProjectsById(pages: StudioProjectListOutput[]): StudioProjectItem[] {
  const seen = new Set<string>();
  const result: StudioProjectItem[] = [];
  for (const page of pages) {
    for (const item of page.items) {
      if (seen.has(item.id)) continue;
      seen.add(item.id);
      result.push(item);
    }
  }
  return result;
}
