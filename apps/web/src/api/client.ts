import { authApi } from "./auth";
import { embedApi } from "./embed";
import { mediaAssetsApi } from "./mediaAssets";
import { productsApi } from "./products";
import { scriptsApi } from "./scripts";
import { settingsApi } from "./settings";
import { tasksApi } from "./tasks";
import { videoProjectsApi } from "./videoProjects";

export {
  ApiProblem,
  ApiResponseParseError,
  ApiTransportError,
  DESKTOP_API_PREFIX,
  apiUrl,
  desktopApiUrl,
  encodePathSegment,
  isAbortError,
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
  ...embedApi,
  ...mediaAssetsApi,
  ...videoProjectsApi,
  ...settingsApi,
  ...tasksApi,
  ...productsApi,
  ...scriptsApi,
};
