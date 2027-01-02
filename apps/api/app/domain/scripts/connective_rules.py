"""Bilingual non-claim connective rules for embedded-claim voiceover (W6-I1 / Design §3.3.2).

Keeps English and Chinese word lists centralized and independently unit-testable so
script validation, TTS gating, and subtitle gating share one deterministic ruleset.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass

from app.domain.scripts.models import ValidationFinding


@dataclass(frozen=True, slots=True)
class ConnectiveRule:
    rule_id: str
    pattern: re.Pattern[str]
    description: str


EN_CONNECTIVE_RULES: tuple[ConnectiveRule, ...] = (
    ConnectiveRule(
        rule_id="CONNECTIVE_NUMERIC_FORBIDDEN",
        pattern=re.compile(r"\d+"),
        description="Digits are forbidden inside non-claim connective text.",
    ),
    ConnectiveRule(
        rule_id="CONNECTIVE_NUMERIC_FORBIDDEN",
        pattern=re.compile(
            r"\b(?:zero|one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|"
            r"twenty|thirty|fifty|hundred|thousand|million|half|double|triple|dozen)\s+"
            r"(?:percent|%|minutes?|mins?|hours?|hrs?|days?|weeks?|months?|years?|"
            r"seconds?|secs?|oz|ounces?|ml|liters?|litres?|grams?|g|kg|lbs?|pounds?|"
            r"bottles?|parts?|modes?|levels?|times?|x|families|moms|parents|"
            r"dollars?|bucks?|cents?|watts?|degrees?|stars?)\b",
            re.IGNORECASE,
        ),
        description="English number words paired with units or quantities are forbidden.",
    ),
    ConnectiveRule(
        rule_id="CONNECTIVE_NUMERIC_FORBIDDEN",
        pattern=re.compile(
            r"\b(?:twice|thrice|double\s+the|triple\s+the|half\s+the|percent|percentage)\b",
            re.IGNORECASE,
        ),
        description="Quantitative multiplier or percentage words are forbidden in connectives.",
    ),
    ConnectiveRule(
        rule_id="CONNECTIVE_CLAIM_FORBIDDEN",
        pattern=re.compile(
            r"\b(?:antibacterial|antimicrobial|kills?\s+germs?|steriliz(?:e|es|ing|ation)|"
            r"disinfect(?:s|ing|ion)?|sanitiz(?:e|es|ing|ation)|boosts?|faster|quicker|"
            r"quieter|silent|whisper[- ]quiet|noiseless|stronger|safer|safe\s+for|"
            r"saves?\s+(?:you\s+)?(?:time|water|money|hours?|minutes?)|proven|clinically|"
            r"medical[- ]grade|hospital[- ]grade|doctor[- ]recommended|"
            r"pediatrician[- ]recommended)\b",
            re.IGNORECASE,
        ),
        description="Unbound efficacy, safety, or performance claims are forbidden.",
    ),
    ConnectiveRule(
        rule_id="CONNECTIVE_CLAIM_FORBIDDEN",
        pattern=re.compile(
            r"\b(?:bpa[- ]free|bps[- ]free|phthalate[- ]free|food[- ]grade|stainless\s+steel|"
            r"titanium|silicone|organic|non[- ]toxic|hypoallergenic|waterproof|"
            r"drop[- ]proof|leak[- ]proof)\b",
            re.IGNORECASE,
        ),
        description="Unbound material or composition claims are forbidden.",
    ),
    ConnectiveRule(
        rule_id="CONNECTIVE_CLAIM_FORBIDDEN",
        pattern=re.compile(
            r"\b(?:fda|ce\s+certified|ul\s+listed|certified|patented|award[- ]winning|"
            r"award|winner|top[- ]rated|bestsell(?:er|ing)|best[- ]selling|"
            r"no\.?\s*1|number\s+one|global\s+no\.?\s*1|sales\s+no\.?\s*1)\b|#\s*1\b",
            re.IGNORECASE,
        ),
        description="Unbound certification, award, or ranking claims are forbidden.",
    ),
    ConnectiveRule(
        rule_id="CONNECTIVE_CLAIM_FORBIDDEN",
        pattern=re.compile(
            r"\b(?:better\s+than|beats?|outperforms?|superior\s+to|unlike\s+other|"
            r"best(?:\s+ever)?|the\s+only|only\s+one|life[- ]changing|game[- ]?changer|"
            r"revolutionary|miracle|magic|never\s+(?:again|fails?)|limited\s+stock|"
            r"selling\s+fast|almost\s+gone|hurry|don't\s+miss\s+out|act\s+now)\b",
            re.IGNORECASE,
        ),
        description="Comparative, superlative, scarcity, or hype claims are forbidden.",
    ),
)

ZH_CONNECTIVE_RULES: tuple[ConnectiveRule, ...] = (
    ConnectiveRule(
        rule_id="CONNECTIVE_NUMERIC_FORBIDDEN",
        pattern=re.compile(r"\d+"),
        description="非卖点口语衔接段禁止出现阿拉伯数字。",
    ),
    ConnectiveRule(
        rule_id="CONNECTIVE_NUMERIC_FORBIDDEN",
        pattern=re.compile(
            r"[零〇一二两俩三四五六七八九十百千万亿半双几]\s*"
            r"(?:小时|时|分钟|分|秒|天|周|月|年|克|千克|公斤|斤|毫升|升|度|倍|"
            r"元|块|折|万|千|百|次|个|只|瓶|件|款|档|级|模式|家庭|妈妈|宝妈|人|成)"
            r"|百分之[零〇一二两三四五六七八九十百千万\d]+"
        ),
        description="非卖点口语衔接段禁止出现中文数词与量词/百分比。",
    ),
    ConnectiveRule(
        rule_id="CONNECTIVE_CLAIM_FORBIDDEN",
        pattern=re.compile(
            r"抗菌|抑菌|除菌|杀菌|消毒|灭菌|防摔|防水|防漏|静音|无声|零噪音|"
            r"省时|省水|省电|省钱|更快|更强|更轻|更静音|食品级|医用级?|医疗级?|"
            r"母婴级|进口|专利|检测|认证|质检|无双酚A|不含BPA|安全无毒|纯钛|不锈钢|硅胶"
        ),
        description="非卖点口语衔接段禁止出现未绑定功效、材质或认证词。",
    ),
    ConnectiveRule(
        rule_id="CONNECTIVE_CLAIM_FORBIDDEN",
        pattern=re.compile(
            r"比.{0,8}更|吊打|碾压|完胜|秒杀|超越|第一|榜首|销量冠军|销冠|"
            r"唯一|最[好强快轻静省大高]|天花板|神器|必备神物|闭眼入|绝绝子|"
            r"革命性|黑科技|限量|抢完即止|手慢无|错过再等"
        ),
        description="非卖点口语衔接段禁止出现对比、极限、排名或稀缺词。",
    ),
)

_MODEL_TOKEN_RE = re.compile(r"\b[A-Za-z]+\d+[A-Za-z0-9-]*\b|\b\d+[A-Za-z]+[A-Za-z0-9-]*\b")
_FORBIDDEN_MASK_TOKENS = frozenset({"no1", "no.1", "#1"})


def extract_product_name_tokens(product_name: str | None) -> tuple[str, ...]:
    """Extract safe product-name and alphanumeric model tokens (e.g., ``M5``, ``M5 Smart``).

    Pure digits and ranking strings like ``#1`` / ``No.1`` are never returned so
    they can never bypass ``CONNECTIVE_NUMERIC_FORBIDDEN``.
    """
    if not product_name or not product_name.strip():
        return ()
    cleaned = product_name.strip()
    tokens: list[str] = []

    def _add(candidate: str) -> None:
        token = candidate.strip()
        if not token:
            return
        if token.isdigit():
            return
        compact = re.sub(r"\s+", "", token.casefold())
        if compact in _FORBIDDEN_MASK_TOKENS or re.fullmatch(r"no\.?\d+", compact):
            return
        if token not in tokens:
            tokens.append(token)

    _add(cleaned)
    for match in _MODEL_TOKEN_RE.finditer(cleaned):
        _add(match.group(0))
    return tuple(sorted(tokens, key=len, reverse=True))


def _mask_allowed_product_names(text: str, allowed_product_names: Sequence[str]) -> str:
    if not allowed_product_names:
        return text
    masked = text
    safe_tokens: list[str] = []
    for raw in allowed_product_names:
        safe_tokens.extend(extract_product_name_tokens(raw))
    for token in sorted(set(safe_tokens), key=len, reverse=True):
        pattern = re.compile(rf"(?<!\w){re.escape(token)}(?!\w)", re.IGNORECASE)
        masked = pattern.sub(lambda m: " " * len(m.group(0)), masked)
    return masked


def validate_non_claim_connective(
    text: str,
    *,
    path: str,
    language: str | None = None,
    market_code: str | None = None,
    allowed_product_names: Sequence[str] = (),
) -> list[ValidationFinding]:
    """Validate that a connective voiceover segment introduces zero new claims or numbers.

    Always runs both English and Chinese rule sets to block mixed-language bypasses,
    plus ``validate_prohibited_text`` for market/global prohibited claims.
    """
    del language  # Both EN and ZH rule sets run unconditionally to block mixed-language bypasses.
    if not text or not text.strip():
        return []

    from app.domain.scripts.validation import validate_prohibited_text

    masked_for_digits = _mask_allowed_product_names(text, allowed_product_names)
    findings: list[ValidationFinding] = []
    seen_rules: set[tuple[str, str]] = set()

    for rule in (*EN_CONNECTIVE_RULES, *ZH_CONNECTIVE_RULES):
        target = masked_for_digits if rule.rule_id == "CONNECTIVE_NUMERIC_FORBIDDEN" else text
        for match in rule.pattern.finditer(target):
            evidence = match.group(0)
            key = (rule.rule_id, evidence.casefold())
            if key in seen_rules:
                continue
            seen_rules.add(key)
            findings.append(
                ValidationFinding(
                    rule_id=rule.rule_id,
                    path=path,
                    message=rule.description,
                    evidence=evidence,
                )
            )

    findings.extend(validate_prohibited_text([(path, text)], market_code=market_code))
    return findings
