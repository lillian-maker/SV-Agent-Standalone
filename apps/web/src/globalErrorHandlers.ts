export function installGlobalErrorHandlers(target: Window = window): () => void {
  const onUnhandledRejection = (event: PromiseRejectionEvent) => {
    event.preventDefault();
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
