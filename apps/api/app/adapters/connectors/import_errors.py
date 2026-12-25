from dataclasses import dataclass

from app.adapters.connectors.ssrf import (
    SourceFetchBlocked,
    SourceTooManyRedirects,
    SourceUrlInvalid,
)


@dataclass(frozen=True, slots=True)
class ImportErrorInfo:
    code: str
    title: str
    detail: str


_DETAIL_BY_CODE: dict[str, ImportErrorInfo] = {
    "SOURCE_URL_INVALID": ImportErrorInfo(
        code="SOURCE_URL_INVALID",
        title="商品链接格式不合法",
        detail="商品链接格式不合法，请输入公开的 HTTP/HTTPS 商品页地址（不支持锚点 # 或账号密码）。",
    ),
    "SOURCE_FETCH_BLOCKED": ImportErrorInfo(
        code="SOURCE_FETCH_BLOCKED",
        title="商品链接被安全策略拦截",
        detail="目标地址指向内网或受限网络，已被安全策略拦截。",
    ),
    "SOURCE_TOO_MANY_REDIRECTS": ImportErrorInfo(
        code="SOURCE_TOO_MANY_REDIRECTS",
        title="页面跳转次数过多",
        detail="页面跳转次数超过上限（最多 3 次），请直接输入最终商品页链接。",
    ),
    "PRODUCT_DATA_MISSING": ImportErrorInfo(
        code="PRODUCT_DATA_MISSING",
        title="未找到商品结构化数据",
        detail="页面未包含有效的 Schema.org 商品信息，请确认链接为商品详情页或改用手动录入。",
    ),
    "SOURCE_FETCH_TIMEOUT": ImportErrorInfo(
        code="SOURCE_FETCH_TIMEOUT",
        title="目标站点响应超时",
        detail="目标站点响应超时，请稍后重试或改用手动录入。",
    ),
    "SOURCE_HTTP_ERROR": ImportErrorInfo(
        code="SOURCE_HTTP_ERROR",
        title="目标站点拒绝访问",
        detail="目标站点拒绝访问或返回错误状态，请确认页面可公开访问。",
    ),
    "SOURCE_UNAVAILABLE": ImportErrorInfo(
        code="SOURCE_UNAVAILABLE",
        title="无法连接目标站点",
        detail="无法连接到目标站点，请检查链接或稍后重试。",
    ),
    "SOURCE_CONTENT_TYPE_UNSUPPORTED": ImportErrorInfo(
        code="SOURCE_CONTENT_TYPE_UNSUPPORTED",
        title="页面内容格式不受支持",
        detail="目标页面内容格式不受支持，仅支持公开网页或 JSON-LD 商品数据。",
    ),
    "SOURCE_TOO_LARGE": ImportErrorInfo(
        code="SOURCE_TOO_LARGE",
        title="页面内容过大",
        detail="目标页面内容超过大小上限（1 MiB），无法导入，请改用手动录入。",
    ),
    "PRODUCT_IMPORT_FAILED": ImportErrorInfo(
        code="PRODUCT_IMPORT_FAILED",
        title="商品导入失败",
        detail="商品导入失败，请稍后重试或改用手动录入。",
    ),
}


def import_error_info_for_code(code: str) -> ImportErrorInfo:
    return _DETAIL_BY_CODE.get(code, _DETAIL_BY_CODE["PRODUCT_IMPORT_FAILED"])


def import_error_detail_for_code(code: str) -> str:
    return import_error_info_for_code(code).detail


def classify_import_error(exc: Exception) -> ImportErrorInfo:
    if isinstance(exc, SourceUrlInvalid):
        return _DETAIL_BY_CODE["SOURCE_URL_INVALID"]
    if isinstance(exc, SourceFetchBlocked):
        if exc.reason == "https_downgrade":
            return ImportErrorInfo(
                code="SOURCE_FETCH_BLOCKED",
                title="商品链接跳转被拦截",
                detail="目标地址尝试从 HTTPS 降级跳转到 HTTP，已被安全策略拦截。",
            )
        if exc.reason == "dns_timeout":
            return ImportErrorInfo(
                code="SOURCE_FETCH_BLOCKED",
                title="域名解析超时",
                detail="目标域名解析超时，请检查链接或稍后重试。",
            )
        return _DETAIL_BY_CODE["SOURCE_FETCH_BLOCKED"]
    if isinstance(exc, SourceTooManyRedirects):
        return _DETAIL_BY_CODE["SOURCE_TOO_MANY_REDIRECTS"]
    code = getattr(exc, "code", None)
    if isinstance(code, str) and code in _DETAIL_BY_CODE:
        return _DETAIL_BY_CODE[code]
    return _DETAIL_BY_CODE["PRODUCT_IMPORT_FAILED"]
