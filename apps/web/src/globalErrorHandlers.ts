import { isAbortError } from "./api/client";

export function installGlobalErrorHandlers(target: Window = window): () => void {
  const onUnhandledRejection = (event: PromiseRejectionEvent) => {
    event.preventDefault();
    if (isAbortError(event.reason)) {
      return;
    }
    const reason = event.reason;
    const summary =
      reason instanceof Error ? `${reason.name}: ${reason.message.slice(0, 200)}` : typeof reason;
    console.error("Unhandled promise rejection", summary);
  };
  target.addEventListener("unhandledrejection", onUnhandledRejection);
  return () => {
    target.removeEventListener("unhandledrejection", onUnhandledRejection);
  };
}
