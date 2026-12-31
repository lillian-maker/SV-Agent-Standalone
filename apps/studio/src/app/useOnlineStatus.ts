import { useEffect, useState } from "react";

import {
  getNetworkOnlineSnapshot,
  reportNetworkOffline,
  reportNetworkOnline,
  subscribeNetworkStatus,
} from "../api/networkStatus";

export function useOnlineStatus(): boolean {
  const [online, setOnline] = useState<boolean>(() => getNetworkOnlineSnapshot());

  useEffect(() => {
    const sync = () => setOnline(getNetworkOnlineSnapshot());
    const handleOnline = () => {
      reportNetworkOnline();
      sync();
    };
    const handleOffline = () => {
      reportNetworkOffline();
      sync();
    };
    const unsubscribe = subscribeNetworkStatus(sync);
    window.addEventListener("online", handleOnline);
    window.addEventListener("offline", handleOffline);
    sync();
    return () => {
      unsubscribe();
      window.removeEventListener("online", handleOnline);
      window.removeEventListener("offline", handleOffline);
    };
  }, []);

  return online;
}
