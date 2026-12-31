import { BrowserRouter } from "react-router-dom";

import { Providers } from "./Providers";
import { StudioRoutes } from "./router";

export function App() {
  return (
    <Providers>
      <BrowserRouter>
        <StudioRoutes />
      </BrowserRouter>
    </Providers>
  );
}

export default App;
