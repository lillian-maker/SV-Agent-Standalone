import { useMemo } from "react";
import { RouterProvider } from "react-router-dom";

import { Providers } from "./Providers";
import { createStudioRouter } from "./router";

export function App() {
  const router = useMemo(() => createStudioRouter(), []);
  return (
    <Providers>
      <RouterProvider router={router} />
    </Providers>
  );
}
export default App;
