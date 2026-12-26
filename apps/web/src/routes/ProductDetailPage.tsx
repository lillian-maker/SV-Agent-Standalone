import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { FormEvent, useEffect, useRef, useState } from "react";
import { Link, useParams } from "react-router-dom";

import { ApiProblem, FactStatus, ProductFact, api } from "../api/client";
import { ConfirmDialog } from "../components/ConfirmDialog";
import { ErrorStateCard } from "../components/ErrorStateCard";
import { generateClientId } from "../features/operationRecovery";

const STATUS_LABEL: Record<FactStatus, string> = {
  proposed: "待确认事实",
  confirmed: "已确认",
  rejected: "已否决",
  locked: "已锁定",
};

const REGULAR_CLAIM_TYPES = [
  { value: "feature", label: "特性 / 卖点" },
  { value: "spec", label: "规格 / 参数" },
  { value: "material", label: "材质 / 成分" },
  { value: "usage", label: "使用方式" },
  { value: "packaging", label: "包装 / 配件" },
  { value: "other", label: "其他" },
] as const;

type RegularClaimType = (typeof REGULAR_CLAIM_TYPES)[number]["value"];

function normalizeClaimType(value: string): RegularClaimType {
  return REGULAR_CLAIM_TYPES.some((item) => item.value === value)
    ? (value as RegularClaimType)
    : "other";
}

function errorMessage(error: unknown): string | null {
  if (error instanceof ApiProblem) return error.problem.detail;
  if (error instanceof Error) return error.message;
  return null;
}

function FactRow({
  productId,
  fact,
  onCreateReplacement,
}: {
  productId: string;
  fact: ProductFact;
  onCreateReplacement: (fact: ProductFact) => void;
}) {
  const queryClient = useQueryClient();
  const [confirmLockOpen, setConfirmLockOpen] = useState(false);
  const transition = useMutation({
    mutationFn: (status: FactStatus) => api.transitionFact(productId, fact.id, status),
    onSuccess: async () => queryClient.invalidateQueries({ queryKey: ["product", productId] }),
  });
  const error = errorMessage(transition.error);
  function lockFact() {
    setConfirmLockOpen(true);
  }
  return (
    <article className="fact-row">
      <div className="fact-meta">
        <span className={`status status-${fact.status}`}>{STATUS_LABEL[fact.status]}</span>
        <span>{fact.claim_type}</span>
        <span>可信度 {Math.round(Number(fact.confidence) * 100)}%</span>
      </div>
      <h3>{fact.claim}</h3>
      <blockquote>{fact.evidence_excerpt}</blockquote>
      <p className="evidence-path">证据：{fact.evidence_kind} · {fact.evidence_locator}</p>
      <div className="fact-actions">
        {fact.status !== "locked" ? (
          <>
            <button
              type="button"
              disabled={transition.isPending || fact.status === "confirmed"}
              onClick={() => transition.mutate("confirmed")}
            >
              确认
            </button>
            <button
              type="button"
              disabled={transition.isPending || fact.status === "rejected"}
              onClick={() => transition.mutate("rejected")}
            >
              否决
            </button>
            <button
              type="button"
              disabled={transition.isPending}
              onClick={lockFact}
            >
              锁定
            </button>
          </>
        ) : (
          <>
            <span className="provider-hint">锁定状态不可原地修改。</span>
            <button
              type="button"
              onClick={() => onCreateReplacement(fact)}
            >
              基于此条创建替代事实
            </button>
          </>
        )}
      </div>
      {error && <div className="inline-error" role="alert">{error}</div>}
      <ConfirmDialog
        open={confirmLockOpen}
        title="锁定商品事实"
        description="锁定后不可撤销，锁定的事实才能支撑商品宣称。确定锁定这条事实吗？"
        confirmLabel="确定锁定"
        variant="danger"
        onConfirm={() => {
          setConfirmLockOpen(false);
          transition.mutate("locked");
        }}
        onCancel={() => setConfirmLockOpen(false)}
      />
    </article>
  );
}

function ManualFactForm({
  productId,
  replacingFact,
  onClearReplacement,
  claimInputRef,
}: {
  productId: string;
  replacingFact: ProductFact | null;
  onClearReplacement: () => void;
  claimInputRef: React.RefObject<HTMLInputElement | null>;
}) {
  const queryClient = useQueryClient();
  const [claimType, setClaimType] = useState<RegularClaimType>("feature");
  const [claim, setClaim] = useState("");
  const [detailValue, setDetailValue] = useState("");
  const [evidenceExcerpt, setEvidenceExcerpt] = useState("");
  const [validationError, setValidationError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const appliedReplacementIdRef = useRef<string | null>(null);

  useEffect(() => {
    if (replacingFact && appliedReplacementIdRef.current !== replacingFact.id) {
      appliedReplacementIdRef.current = replacingFact.id;
      setClaimType(normalizeClaimType(replacingFact.claim_type));
      setClaim(replacingFact.claim);
      setEvidenceExcerpt(replacingFact.evidence_excerpt);
      setDetailValue("");
      setValidationError(null);
      setNotice(null);
    } else if (!replacingFact && appliedReplacementIdRef.current !== null) {
      appliedReplacementIdRef.current = null;
    }
  }, [replacingFact]);

  const create = useMutation({
    mutationFn: () => {
      const value: Record<string, unknown> = {
        text: detailValue.trim() || claim.trim(),
      };
      if (replacingFact) {
        value.supersedes_fact_id = replacingFact.id;
      }
      return api.createFact(productId, {
        claim_type: claimType,
        claim: claim.trim(),
        value,
        evidence_excerpt: evidenceExcerpt.trim(),
      });
    },
    onSuccess: async () => {
      setClaim("");
      setDetailValue("");
      setEvidenceExcerpt("");
      setValidationError(null);
      setNotice(
        replacingFact
          ? "已创建替代事实（待确认），原锁定事实保持不可变。"
          : "已添加常规事实（待确认），确认或锁定后可用于生成脚本。",
      );
      onClearReplacement();
      await queryClient.invalidateQueries({ queryKey: ["product", productId] });
    },
  });

  function submit(event: FormEvent) {
    event.preventDefault();
    if (create.isPending) return;
    setNotice(null);
    const trimmedClaim = claim.trim();
    const trimmedEvidence = evidenceExcerpt.trim();
    if (!trimmedClaim) {
      setValidationError("请填写事实声明。");
      return;
    }
    if (trimmedClaim.length > 500) {
      setValidationError("事实声明不能超过 500 个字符。");
      return;
    }
    if (!trimmedEvidence) {
      setValidationError("请填写证据摘录。");
      return;
    }
    if (trimmedEvidence.length > 1000) {
      setValidationError("证据摘录不能超过 1000 个字符。");
      return;
    }
    setValidationError(null);
    create.mutate();
  }

  const apiError = errorMessage(create.error);

  return (
    <form className="editor-form manual-fact-form" onSubmit={submit} noValidate>
      <div className="section-heading">
        <div>
          <h2>新增常规事实</h2>
        </div>
        <span>提交后为待确认状态</span>
      </div>
      <p className="provider-hint">
        手工录入的事实由服务端固定标记为人工声明（user_assertion/manual-form），确认或锁定后才可用于生成脚本。
      </p>
      {replacingFact && (
        <div className="provider-notice" role="status">
          <span>
            正在基于已锁定事实创建替代事实（原事实保持不可变，新事实将进入待确认流程）。
          </span>{" "}
          <button
            type="button"
            className="button button-secondary"
            onClick={() => {
              onClearReplacement();
              setClaim("");
              setDetailValue("");
              setEvidenceExcerpt("");
              setValidationError(null);
            }}
          >
            取消替代
          </button>
        </div>
      )}
      <div className="field-row">
        <label>
          事实类型
          <select
            value={claimType}
            onChange={(event) => setClaimType(event.target.value as RegularClaimType)}
          >
            {REGULAR_CLAIM_TYPES.map((option) => (
              <option key={option.value} value={option.value}>
                {option.label}
              </option>
            ))}
          </select>
        </label>
        <label>
          补充数值或说明（可选）
          <input
            value={detailValue}
            onChange={(event) => setDetailValue(event.target.value)}
            placeholder="例如：300ml / BPA-free"
            maxLength={500}
          />
        </label>
      </div>
      <label>
        事实声明
        <input
          ref={claimInputRef}
          value={claim}
          onChange={(event) => setClaim(event.target.value)}
          placeholder="例如：瓶身支持洗碗机上层清洗"
          maxLength={500}
          required
        />
      </label>
      <label>
        证据摘录
        <textarea
          value={evidenceExcerpt}
          onChange={(event) => setEvidenceExcerpt(event.target.value)}
          placeholder="粘贴说明书、包装图或商品详情中的依据原文"
          maxLength={1000}
          required
        />
      </label>
      {validationError && (
        <div className="inline-error" role="alert">
          {validationError}
        </div>
      )}
      {apiError && (
        <div className="inline-error" role="alert">
          提交失败：{apiError}
        </div>
      )}
      {notice && (
        <p className="provider-notice" role="status">
          {notice}
        </p>
      )}
      <div className="form-actions">
        <button
          className="button button-primary"
          type="submit"
          disabled={create.isPending}
        >
          {create.isPending
            ? "提交中…"
            : replacingFact
              ? "提交替代事实"
              : "添加常规事实"}
        </button>
      </div>
    </form>
  );
}

const PROMOTION_SCOPE = { market: "US", channel: "tiktok_shop", timezone: "America/Los_Angeles" };

function timestampIsValid(value: string): boolean {
  if (!/^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:?\d{2})$/.test(value)) return false;
  return Number.isFinite(Date.parse(value));
}

function PromotionFactForm({ productId }: { productId: string }) {
  const queryClient = useQueryClient();
  const [kind, setKind] = useState<"percent_off" | "amount_off">("percent_off");
  const [percent, setPercent] = useState("");
  const [amount, setAmount] = useState("");
  const [effectiveFrom, setEffectiveFrom] = useState("");
  const [effectiveTo, setEffectiveTo] = useState("");
  const [evidence, setEvidence] = useState("");
  const fromValid = effectiveFrom === "" || timestampIsValid(effectiveFrom);
  const toValid = effectiveTo === "" || timestampIsValid(effectiveTo);
  const rangeInvalid =
    Boolean(effectiveFrom && effectiveTo && fromValid && toValid) &&
    Date.parse(effectiveTo) <= Date.parse(effectiveFrom);
  const create = useMutation({
    mutationFn: () => api.createPromotionFact(productId, {
      value: kind === "percent_off"
        ? { schema_version: "promotion-v1", kind, percent, market: PROMOTION_SCOPE.market, channel: PROMOTION_SCOPE.channel, timezone: PROMOTION_SCOPE.timezone, effective_from: effectiveFrom, effective_to: effectiveTo }
        : { schema_version: "promotion-v1", kind, amount, currency: "USD", market: PROMOTION_SCOPE.market, channel: PROMOTION_SCOPE.channel, timezone: PROMOTION_SCOPE.timezone, effective_from: effectiveFrom, effective_to: effectiveTo },
      evidence_excerpt: evidence,
    }, generateClientId()),
    onSuccess: async () => {
      setPercent("");
      setAmount("");
      setEffectiveFrom("");
      setEffectiveTo("");
      setEvidence("");
      await queryClient.invalidateQueries({ queryKey: ["product", productId] });
    },
  });
  function submit(event: FormEvent) {
    event.preventDefault();
    if (!fromValid || !toValid || rangeInvalid) return;
    create.mutate();
  }
  return <form className="editor-form promotion-fact-form" onSubmit={submit}>
    <div className="section-heading"><div><h2>受控优惠事实</h2></div><span>仅 TikTok Shop US · 最终 CTA</span></div>
    <p className="selection-help">优惠码、原价、倒计时、限量和自由促销文案不被支持。确认或锁定后才可用于有效期内的最终 CTA。</p>
    <p className="provider-hint">
      适用范围固定为 Market <code>{PROMOTION_SCOPE.market}</code> · Channel <code>{PROMOTION_SCOPE.channel}</code> · Timezone <code>{PROMOTION_SCOPE.timezone}</code>，随本条事实一同保存。
    </p>
    <div className="field-row"><label>优惠类型<select value={kind} onChange={(event) => setKind(event.target.value as typeof kind)}><option value="percent_off">百分比优惠</option><option value="amount_off">固定金额优惠</option></select></label><label>{kind === "percent_off" ? "百分比" : "金额（USD）"}<input required inputMode="decimal" value={kind === "percent_off" ? percent : amount} onChange={(event) => kind === "percent_off" ? setPercent(event.target.value) : setAmount(event.target.value)} /></label></div>
    <div className="field-row">
      <label>开始（含 UTC offset）<input required placeholder="2026-08-14T09:00:00-07:00" value={effectiveFrom} onChange={(event) => setEffectiveFrom(event.target.value)} aria-invalid={!fromValid || rangeInvalid} /></label>
      <label>结束（含 UTC offset）<input required placeholder="2026-08-15T23:59:59-07:00" value={effectiveTo} onChange={(event) => setEffectiveTo(event.target.value)} aria-invalid={!toValid || rangeInvalid} /></label>
    </div>
    {(!fromValid || !toValid) && (
      <p className="inline-error" role="alert">时间格式需为含时区偏移的 ISO 8601，例如 2026-08-14T09:00:00-07:00；修正后再提交。</p>
    )}
    {rangeInvalid && (
      <p className="inline-error" role="alert">结束时间必须晚于开始时间。</p>
    )}
    <label>人工证据摘录<textarea required value={evidence} onChange={(event) => setEvidence(event.target.value)} /></label>
    {create.error instanceof Error && <div className="inline-error" role="alert">{create.error.message}</div>}
    <div className="form-actions"><button className="button button-secondary" disabled={create.isPending || !fromValid || !toValid || rangeInvalid}>添加 Promotion Fact</button></div>
  </form>;
}

export function ProductDetailPage() {
  const { id = "" } = useParams();
  const [replacingFact, setReplacingFact] = useState<ProductFact | null>(null);
  const claimInputRef = useRef<HTMLInputElement | null>(null);
  const product = useQuery({ queryKey: ["product", id], queryFn: ({ signal }) => api.getProduct(id, { signal }), enabled: Boolean(id) });
  if (product.isPending) return <section className="page"><div className="state-card">正在恢复商品快照…</div></section>;
  if (product.isError) {
    const problem = product.error instanceof ApiProblem ? product.error.problem : null;
    return (
      <section className="page">
        <Link className="back-link" to="/products">← 返回商品</Link>
        <ErrorStateCard
          title="商品读取失败"
          message={problem?.detail ?? "商品不存在或暂时无法读取。"}
          code={problem?.code}
          onRetry={() => void product.refetch()}
        />
      </section>
    );
  }
  const data = product.data;
  const readyFacts = data.facts.filter((fact) => fact.status === "confirmed" || fact.status === "locked").length;
  function handleCreateReplacement(fact: ProductFact) {
    setReplacingFact(fact);
    queueMicrotask(() => claimInputRef.current?.focus());
  }
  return (
    <section className="page page-wide">
      <Link className="back-link" to="/products">← 返回商品</Link>
      <div className="detail-hero">
        <div><h1>{data.snapshot.title}</h1><p>{data.snapshot.description || "暂无描述"}</p></div>
        <div className="snapshot-stamp"><span>摘要</span><code>{data.snapshot.canonical_digest.slice(0, 12)}</code><span>{new Date(data.snapshot.created_at).toLocaleString("zh-CN")}</span></div>
      </div>
      <div className="metrics-strip">
        <div><strong>{data.facts.length}</strong><span>全部事实</span></div>
        <div><strong>{readyFacts}</strong><span>可用于脚本</span></div>
        <div><strong>{data.snapshot.price_amount || "—"}</strong><span>{data.snapshot.price_currency || "未设置价格"}</span></div>
        {readyFacts > 0 ? (
          <Link className="button button-primary" to={`/products/${id}/generate`}>生成脚本</Link>
        ) : (
          <button
            type="button"
            className="button button-primary"
            disabled
            aria-describedby="generate-script-disabled-hint"
          >
            生成脚本
          </button>
        )}
      </div>
      {readyFacts === 0 && (
        <p id="generate-script-disabled-hint" className="provider-notice" role="status">
          尚无已确认或已锁定的事实，无法生成脚本。请先在下方新增常规事实并将状态设为“已确认”或“已锁定”。
        </p>
      )}
      <div className="section-heading"><div><h2>事实台账</h2></div><span>仅 confirmed / locked 事实可以支持商品声明</span></div>
      {data.facts.length === 0 ? (
        <div className="empty-state compact">
          <h2>暂无事实</h2>
          <p>请使用下方“新增常规事实”表单补充有证据的事实，确认或锁定后再生成脚本。</p>
        </div>
      ) : (
        <div className="fact-list">
          {data.facts.map((fact) => (
            <FactRow
              key={fact.id}
              productId={id}
              fact={fact}
              onCreateReplacement={handleCreateReplacement}
            />
          ))}
        </div>
      )}
      <ManualFactForm
        productId={id}
        replacingFact={replacingFact}
        onClearReplacement={() => setReplacingFact(null)}
        claimInputRef={claimInputRef}
      />
      <PromotionFactForm productId={id} />
    </section>
  );
}
