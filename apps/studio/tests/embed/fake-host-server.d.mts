export interface FakeHostInstance {
  url: string;
  origin: string;
  close: () => Promise<void>;
}

export function createEphemeralTicketMinter(options?: {
  issuer?: string;
  audience?: string;
}): {
  mint: (params?: {
    role?: string;
    ttlSeconds?: number;
    acct?: string;
    replay?: boolean;
  }) => string;
};

export function createFakeHostServer(options?: {
  port?: number;
  host?: string;
}): Promise<FakeHostInstance>;
