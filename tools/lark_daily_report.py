#!/usr/bin/env python3
"""Clone 日报飞书写入工具（幂等，同日替换不重复）。

用法:
  python3 tools/lark_daily_report.py --selftest          # 首次配置自检（含最小写入验证）
  python3 tools/lark_daily_report.py --file report.json  # dry-run 预览（默认不写）
  python3 tools/lark_daily_report.py --file report.json --apply
  python3 tools/lark_daily_report.py --md-check <file> [--fix]
  python3 tools/lark_daily_report.py --verify            # 回读今天板块核对

report.json 字段: {"日期": "2026-11-08（周日）", "今日进展": "1. ...\n1.1 ...",
                  "验证结果": "...", "没做完的": "..."}

凭据只读仓外 0600 文件（默认 ~/.config/clone-lark/credentials.json，
可用环境变量 CLONE_LARK_CREDENTIALS 覆盖），不打印、不写死。
"""

from __future__ import annotations

import argparse
import json
import os
import re
import stat
import sys
import urllib.error
import urllib.request

DOC_ID = "MKrZdU57foQdoyxk84McuRUBnqh"
DOC_URL = "https://momcozy-in.feishu.cn/docx/MKrZdU57foQdoyxk84McuRUBnqh"

LARK_API = "https://open.feishu.cn"
TOKEN_PATH = "/open-apis/auth/v3/tenant_access_token/internal"
DOC_PATH = "/open-apis/docx/v1/documents/" + DOC_ID
SECTION_ORDER = ("今日进展", "验证结果", "没做完的")
# 参照 Guard-Agent日报 模版：h2 只写「YYYY-MM-DD（周X）」
DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}（周.）$")

BLOCK_H2 = 4  # heading2
BLOCK_H3 = 5  # heading3
BLOCK_TEXT = 2

_ok = "\033[32mPASS\033[0m"
_fail = "\033[31mFAIL\033[0m"


def _credential_path() -> str:
    return os.environ.get(
        "CLONE_LARK_CREDENTIALS",
        os.path.expanduser("~/.config/clone-lark/credentials.json"),
    )


def load_credentials(path: str | None = None) -> dict:
    path = path or _credential_path()
    if not os.path.isfile(path):
        raise SystemExit(f"FAIL 凭据文件不存在: {path}")
    mode = stat.S_IMODE(os.stat(path).st_mode)
    if mode != 0o600:
        raise SystemExit(f"FAIL 凭据文件权限 {oct(mode)} != 0600: {path}")
    with open(path, encoding="utf-8") as fh:
        creds = json.load(fh)
    if not creds.get("app_id") or not creds.get("app_secret"):
        raise SystemExit("FAIL 凭据缺少 app_id/app_secret")
    return creds


def _fetch_token(creds: dict) -> str:
    req = urllib.request.Request(
        LARK_API + TOKEN_PATH,
        data=json.dumps({"app_id": creds["app_id"], "app_secret": creds["app_secret"]}).encode(),
        headers={"Content-Type": "application/json; charset=utf-8"},
    )
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            payload = json.loads(resp.read())
    except urllib.error.URLError as exc:
        raise SystemExit(f"FAIL 拿不到 tenant_access_token: {exc}") from exc
    if payload.get("code") != 0:
        raise SystemExit(f"FAIL tenant_access_token 返回 code={payload.get('code')} msg={payload.get('msg')}")
    return payload["tenant_access_token"]


def api_request(method: str, path: str, token: str, body: dict | None = None) -> dict:
    url = LARK_API + path if path.startswith("/") else path
    req = urllib.request.Request(
        url,
        method=method,
        data=json.dumps(body).encode() if body is not None else None,
        headers={
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json; charset=utf-8",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=20) as resp:
            payload = json.loads(resp.read())
    except urllib.error.HTTPError as exc:
        raise SystemExit(f"FAIL {method} {path} -> HTTP {exc.code}: {exc.read()[:300]!r}") from exc
    except urllib.error.URLError as exc:
        raise SystemExit(f"FAIL {method} {path} 网络错误: {exc}") from exc
    if payload.get("code") != 0:
        raise SystemExit(f"FAIL {method} {path} code={payload.get('code')} msg={payload.get('msg')}")
    return payload.get("data", {})


def get_token(creds: dict) -> str:
    return _fetch_token(creds)


def doc_meta(token: str) -> dict:
    return api_request("GET", DOC_PATH, token=token)


def _page_children(token: str) -> list[dict]:
    """页面直属子块（有序）；blocks 列表含页面块本身，须过滤。"""
    data = api_request("GET", DOC_PATH + "/blocks?page_size=500", token=token)
    return [b for b in data.get("items", []) if b.get("parent_id") == DOC_ID]


def block_text(block: dict) -> str:
    key = next(
        (k for k in ("heading1", "heading2", "heading3", "text", "bullet", "ordered")
         if k in block),
        None,
    )
    if key is None:
        return ""
    return "".join(
        el.get("text_run", {}).get("content", "") for el in block[key].get("elements", [])
    )


def find_day_range(children: list[dict], date_title: str) -> tuple[int, int] | None:
    """今天 h2 所在 [start, end)；找不到返回 None。"""
    start = None
    for i, block in enumerate(children):
        if block.get("block_type") == BLOCK_H2:
            if start is None and block_text(block) == date_title:
                start = i
            elif start is not None:
                return start, i
    if start is None:
        return None
    return start, len(children)


def _text_elements(content: str) -> list[dict]:
    return [{"text_run": {"content": content}}]


def build_blocks(report: dict) -> list[dict]:
    date_title = report["日期"].strip()
    if not DATE_RE.match(date_title):
        raise SystemExit("FAIL 日期字段须为「YYYY-MM-DD（周X）」格式，如 2026-11-08（周日）")
    blocks: list[dict] = [
        {"block_type": BLOCK_H2, "heading2": {"elements": _text_elements(date_title)}},
    ]
    for section in SECTION_ORDER:
        blocks.append(
            {"block_type": BLOCK_H3, "heading3": {"elements": _text_elements(section)}}
        )
        lines = [ln.strip() for ln in str(report.get(section, "")).splitlines() if ln.strip()]
        if not lines:
            lines = ["无"]
        for line in lines:
            blocks.append(
                {"block_type": BLOCK_TEXT, "text": {"elements": _text_elements(line)}}
            )
    return blocks


def preview(report: dict) -> list[dict]:
    return build_blocks(report)


def apply_report(report: dict, token: str) -> dict:
    date_title = report["日期"].strip()
    children = _page_children(token)
    new_blocks = build_blocks(report)
    rng = find_day_range(children, date_title)
    if rng is None:
        index = len(children)
        deleted = 0
    else:
        start, end = rng
        api_request(
            "DELETE",
            f"{DOC_PATH}/blocks/{DOC_ID}/children/batch_delete",
            token=token,
            body={"start_index": start, "end_index": end},
        )
        index = start
        deleted = end - start
    api_request(
        "POST",
        f"{DOC_PATH}/blocks/{DOC_ID}/children",
        token=token,
        body={"children": new_blocks, "index": index},
    )
    return {"replaced": deleted, "inserted": len(new_blocks)}


def verify_day(token: str, date_title: str) -> dict:
    children = _page_children(token)
    rng = find_day_range(children, date_title)
    if rng is None:
        raise SystemExit(f"FAIL 回读找不到板块: {date_title}")
    start, end = rng
    section, counts = None, {}
    for block in children[start:end]:
        btype = block.get("block_type")
        text = block_text(block)
        if btype == BLOCK_H3:
            section = text
            counts[section] = 0
        elif btype == BLOCK_TEXT and section:
            counts[section] = counts.get(section, 0) + 1
    return {"counts": counts, "range": [start, end]}


def md_check(path: str, fix: bool) -> int:
    with open(path, "rb") as fh:
        raw = fh.read()
    problems = []
    if b"\x00" in raw:
        problems.append("含 NUL 字节")
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError as exc:
        problems.append(f"非 UTF-8: {exc}")
        text = None
    if text is not None:
        core = text[:-1] if text.endswith("\n") else text
        if core.endswith("\r"):
            core = core[:-1]
        if core != core.rstrip(" \t\x00"):
            problems.append("尾部有空格/填充")
        if not core.strip():
            problems.append("文件为空")
        if fix and problems:
            with open(path, "w", encoding="utf-8") as fh:
                fh.write(core.rstrip(" \t\x00") + "\n")
            print(f"已清理并重写: {path}")
            return md_check(path, fix=False)
    if problems:
        print(f"{_fail} {path}: {'; '.join(problems)}")
        return 1
    print(f"{_ok} {path} 填充检查通过 ({len(raw)} 字节)")
    return 0


def selftest(write_probe: bool) -> int:
    print(f"[1/5] 凭据文件 {_credential_path()}")
    creds = load_credentials()
    print(f"  {_ok} 存在且 0600")

    print("[2/5] tenant_access_token")
    token = get_token(creds)
    print(f"  {_ok} 已获取（不打印）")

    print("[3/5] 文档元信息")
    meta = doc_meta(token)["document"]
    print(f"  {_ok} title={meta.get('title')!r} revision_id={meta.get('revision_id')}")
    print(f"  doc={DOC_URL}")

    print("[4/5] 读取文档结构")
    children = _page_children(token)
    h2s = [block_text(b) for b in children if b.get("block_type") == BLOCK_H2]
    print(f"  {_ok} 顶层块 {len(children)} 个，h2 板块: {h2s if h2s else '（暂无）'}")

    print("[5/5] 写入权限验证" if write_probe else "[5/5] 写入权限验证（--no-write-probe 跳过）")
    if write_probe:
        marker = "clone-selftest-marker"
        children = _page_children(token)
        api_request(
            "POST",
            f"{DOC_PATH}/blocks/{DOC_ID}/children",
            token=token,
            body={"children": [{"block_type": BLOCK_TEXT,
                                "text": {"elements": _text_elements(marker)}}],
                  "index": len(children)},
        )
        children = _page_children(token)
        hit = [i for i, b in enumerate(children) if block_text(b) == marker]
        assert hit, "写入后回读不到 marker"
        api_request(
            "DELETE",
            f"{DOC_PATH}/blocks/{DOC_ID}/children/batch_delete",
            token=token,
            body={"start_index": hit[0], "end_index": hit[0] + 1},
        )
        children = _page_children(token)
        assert not any(block_text(b) == marker for b in children), "删除后 marker 仍在"
        print("  PASS 最小写入→回读→删除闭环，编辑权限确认")
    print("SELFTEST ALL GREEN")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Clone 日报飞书写入工具")
    parser.add_argument("--selftest", action="store_true")
    parser.add_argument("--no-write-probe", action="store_true")
    parser.add_argument("--file", help="日报 JSON 文件")
    parser.add_argument("--apply", action="store_true", help="实际写入（默认仅预览）")
    parser.add_argument("--verify", action="store_true", help="回读今天板块核对")
    parser.add_argument("--md-check", metavar="MD", help="md 填充检查")
    parser.add_argument("--fix", action="store_true", help="md 填充检查红时清理重写")
    args = parser.parse_args(argv)

    if args.selftest:
        return selftest(write_probe=not args.no_write_probe)

    if args.md_check:
        return md_check(args.md_check, args.fix)

    if args.verify:
        creds = load_credentials()
        token = get_token(creds)
        today = None
        for b in _page_children(token):
            if b.get("block_type") == BLOCK_H2 and DATE_RE.match(block_text(b)):
                today = block_text(b)
        if not today:
            raise SystemExit("FAIL 文档中没有任何「YYYY-MM-DD（周X）」板块")
        info = verify_day(token, today)
        print(f"回读 {today}: {json.dumps(info['counts'], ensure_ascii=False)}")
        return 0

    if args.file:
        with open(args.file, encoding="utf-8") as fh:
            report = json.load(fh)
        missing = [k for k in ("日期", *SECTION_ORDER) if k not in report]
        if missing:
            raise SystemExit(f"FAIL JSON 缺字段: {missing}")
        if not args.apply:
            print("== DRY-RUN 预览（未写入）==")
            kind_map = {BLOCK_H2: "H2", BLOCK_H3: "H3", BLOCK_TEXT: "条目"}
            for blk in preview(report):
                print(f"  [{kind_map[blk['block_type']]}] {block_text(blk)}")
            print("确认无误后加 --apply 写入")
            return 0
        creds = load_credentials()
        token = get_token(creds)
        result = apply_report(report, token)
        info = verify_day(token, report["日期"].strip())
        print(f"PASS 已写入: 替换旧块 {result['replaced']} 个，插入 {result['inserted']} 个")
        print(f"回读核对: {json.dumps(info['counts'], ensure_ascii=False)}")
        return 0

    parser.print_help()
    return 2


if __name__ == "__main__":
    sys.exit(main())
