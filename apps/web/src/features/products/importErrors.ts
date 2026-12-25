import { ApiProblem } from "../../api/client";

export const IMPORT_ERROR_MESSAGES: Record<string, string> = {
  SOURCE_URL_INVALID:
    "商品链接格式不合法，请输入公开的 HTTP/HTTPS 商品页地址（不支持锚点 # 或账号密码）。",
  SOURCE_FETCH_BLOCKED: "目标地址指向内网或受限网络，已被安全策略拦截。",
  SOURCE_TOO_MANY_REDIRECTS:
    "页面跳转次数超过上限（最多 3 次），请直接输入最终商品页链接。",
  PRODUCT_DATA_MISSING:
    "页面未包含有效的 Schema.org 商品信息，请确认链接为商品详情页或改用手动录入。",
  SOURCE_FETCH_TIMEOUT: "目标站点响应超时，请稍后重试或改用手动录入。",
  SOURCE_HTTP_ERROR: "目标站点拒绝访问或返回错误状态，请确认页面可公开访问。",
  SOURCE_UNAVAILABLE: "无法连接到目标站点，请检查链接或稍后重试。",
  SOURCE_CONTENT_TYPE_UNSUPPORTED:
    "目标页面内容格式不受支持，仅支持公开网页或 JSON-LD 商品数据。",
  SOURCE_TOO_LARGE: "目标页面内容超过大小上限（1 MiB），无法导入，请改用手动录入。",
  PRODUCT_IMPORT_FAILED: "商品导入失败，请稍后重试或改用手动录入。",
};

function hasChinese(text: string): boolean {
  return /[\u4e00-\u9fff]/.test(text);
}

export function resolveImportErrorMessage(
  errorCode: string | null | undefined,
  detail: string | null | undefined,
): string {
  if (detail && hasChinese(detail)) return detail;
  if (errorCode && errorCode in IMPORT_ERROR_MESSAGES) {
    return IMPORT_ERROR_MESSAGES[errorCode];
  }
  return detail || IMPORT_ERROR_MESSAGES.PRODUCT_IMPORT_FAILED;
}

export function formatProductImportError(error: unknown): string {
  if (error instanceof ApiProblem) {
    return resolveImportErrorMessage(error.problem.code, error.problem.detail);
  }
  if (error instanceof Error) {
    return error.message;
  }
  return IMPORT_ERROR_MESSAGES.PRODUCT_IMPORT_FAILED;
}
