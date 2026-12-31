export declare function scanDistCssForSpacingShadowing(
  cssContent: string,
  fileName?: string,
): string[];

export declare function checkLazyChunkBudgets(
  lazyJsChunks: Array<{ file: string; raw: number; gzip: number }>,
  maxLazyJsGzip?: number,
): string[];

export declare function scanEntrySourcemapSources(
  sources: string[],
  entryFile?: string,
): string[];

export declare function scanDistForMapFiles(distDir: string): string[];

export declare function scanDistForMockArtifacts(distDir: string): string[];

export declare function scanSourcemapForMockSources(
  sources: string[],
  fileName?: string,
): string[];
