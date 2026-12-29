export function createMockApiMiddleware(): (
  req: unknown,
  res: unknown,
  next: () => void,
) => Promise<void>;
