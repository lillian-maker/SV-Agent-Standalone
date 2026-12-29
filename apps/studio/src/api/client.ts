import { authApi } from "./auth";
import { mediaAssetsApi } from "./mediaAssets";
import { productsApi } from "./products";
import { scriptsApi } from "./scripts";
import { studioApi } from "./studio";
import { videoProjectsApi } from "./videoProjects";

export {
  ApiForbiddenEndpointError,
  ApiForbiddenHeaderError,
  ApiProblem,
  ApiResponseParseError,
  ApiTransportError,
  apiUrl,
  assertAllowedEndpoint,
  clearCsrfToken,
  encodePathSegment,
  ensureCsrfToken,
  getCachedCsrfToken,
  isAbortError,
  notifyUnauthorized,
  registerUnauthorizedHandler,
} from "./http";
export {
  buildMediaPath,
  getAuthorizedMediaUrl,
  getMediaDirectUrl,
  type MediaResource,
} from "./media";
export type * from "./types";

export const api = {
  ...authApi,
  ...mediaAssetsApi,
  ...productsApi,
  ...scriptsApi,
  ...studioApi,
  ...videoProjectsApi,
};
