type Listener = () => void;

let transportOffline = false;
const listeners = new Set<Listener>();

function emit(): void {
  for (const listener of listeners) {
    listener();
  }
}

export function reportNetworkOffline(): void {
  if (transportOffline) return;
  transportOffline = true;
  emit();
}

export function reportNetworkOnline(): void {
  if (!transportOffline) return;
  transportOffline = false;
  emit();
}

export function resetNetworkStatusForTests(): void {
  transportOffline = false;
  listeners.clear();
}

export function getNetworkOnlineSnapshot(): boolean {
  const browserOnline = typeof navigator !== "undefined" ? navigator.onLine : true;
  return browserOnline && !transportOffline;
}

export function subscribeNetworkStatus(listener: Listener): () => void {
  listeners.add(listener);
  return () => {
    listeners.delete(listener);
  };
}
