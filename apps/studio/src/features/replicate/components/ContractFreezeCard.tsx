import { useQuery } from "@tanstack/react-query";
import { useMemo, useRef, useState } from "react";
import { Link } from "react-router-dom";

import { ApiProblem } from "../../../api/http";
import { productsApi } from "../../../api/products";
import { PrimaryButton } from "../../../components/ui/Button";
import { Card, CardContent, CardHeader, CardTitle } from "../../../components/ui/Card";
import { CustomCheckbox } from "../../../components/ui/CustomCheckbox";
import { CustomSelect } from "../../../components/ui/CustomSelect";
import { StatusBadge } from "../../../components/ui/StatusBadge";
import { SurfaceWell } from "../../../components/ui/SurfaceWell";
import { generateClientId } from "../../operationRecovery";
import { replicateApi } from "../api";
import {
  MECHANISM_COMPONENTS,
  VIRAL_REPLICATION_MECHANISMS,
  type ViralReplicationMechanism,
} from "../constants";
import {
  localizeComponent,
  localizeMechanism,
  type ReplicateMessages,
} from "../messages";

export interface ContractFreezeCardProps {
  jobId: string;
  initialProductId: string | null;
  initialMechanism: string | null;
  isFrozen: boolean;
  m: ReplicateMessages;
  onFrozen: () => void;
  onError: (code: string, retryAfter?: number) => void;
}

export function ContractFreezeCard({
  jobId,
  initialProductId,
  initialMechanism,
  isFrozen,
  m,
  onFrozen,
  onError,
}: ContractFreezeCardProps) {
  const validInitialMechanism: ViralReplicationMechanism =
    initialMechanism && (VIRAL_REPLICATION_MECHANISMS as readonly string[]).includes(initialMechanism)
      ? (initialMechanism as ViralReplicationMechanism)
      : "proof-demonstration";

  const [productId, setProductId] = useState(initialProductId ?? "");
  const [selectedFactIds, setSelectedFactIds] = useState<string[]>([]);
  const [mechanism, setMechanism] = useState<ViralReplicationMechanism>(validInitialMechanism);
  const [component, setComponent] = useState<string>(
    MECHANISM_COMPONENTS[validInitialMechanism][0],
  );
  const [submitting, setSubmitting] = useState(false);
  const freezeKeyRef = useRef<string | null>(null);

  const productsQuery = useQuery({
    queryKey: ["studio", "products", "for-replicate"],
    queryFn: ({ signal }) => productsApi.listStudioProducts({ limit: 50 }, { signal }),
    enabled: !isFrozen,
    retry: false,
  });

  const productDetailQuery = useQuery({
    queryKey: ["studio", "product-detail", productId],
    queryFn: ({ signal }) => productsApi.getStudioProduct(productId, { signal }),
    enabled: !isFrozen && Boolean(productId),
    retry: false,
  });

  const productOptions = useMemo(
    () =>
      (productsQuery.data?.items ?? []).map((p) => ({
        value: p.product_id,
        label: p.title,
      })),
    [productsQuery.data?.items],
  );

  const mechanismOptions = useMemo(
    () =>
      VIRAL_REPLICATION_MECHANISMS.map((mech) => ({
        value: mech,
        label: localizeMechanism(mech, m),
      })),
    [m],
  );

  const componentOptions = useMemo(
    () =>
      MECHANISM_COMPONENTS[mechanism].map((comp) => ({
        value: comp,
        label: localizeComponent(comp, m),
      })),
    [mechanism, m],
  );

  const facts = productDetailQuery.data?.facts ?? [];

  const handleMechanismChange = (next: string) => {
    const valid = next as ViralReplicationMechanism;
    setMechanism(valid);
    setComponent(MECHANISM_COMPONENTS[valid][0]);
  };

  const toggleFact = (factId: string, checked: boolean) => {
    setSelectedFactIds((prev) =>
      checked ? [...new Set([...prev, factId])] : prev.filter((id) => id !== factId),
    );
  };

  const handleFreeze = async () => {
    if (!productId || selectedFactIds.length === 0 || submitting) return;
    setSubmitting(true);
    const key = freezeKeyRef.current ?? generateClientId();
    freezeKeyRef.current = key;
    try {
      await replicateApi.freezeContract(
        jobId,
        {
          product_id: productId,
          selected_fact_ids: selectedFactIds,
          excluded_fact_ids: [],
          primary_mechanism: mechanism,
          selected_component: component,
        },
        { idempotencyKey: key },
      );
      freezeKeyRef.current = null;
      onFrozen();
    } catch (err) {
      if (err instanceof ApiProblem) {
        onError(err.problem.code, err.problem.retry_after_seconds);
      } else {
        onError("GENERIC");
      }
    } finally {
      setSubmitting(false);
    }
  };

  if (isFrozen) {
    return (
      <Card data-testid="vr-contract-frozen-card">
        <CardHeader>
          <div className="flex flex-wrap items-center gap-sm">
            <CardTitle>{m.freezeHeading}</CardTitle>
            <StatusBadge variant="success">{m.freezeFrozenBadge}</StatusBadge>
          </div>
        </CardHeader>
        <CardContent>
          <p className="m-0 text-body-sm text-on-surface-body">{m.freezeFrozenBody}</p>
        </CardContent>
      </Card>
    );
  }

  return (
    <Card data-testid="vr-contract-freeze-form">
      <CardHeader>
        <CardTitle>{m.freezeHeading}</CardTitle>
      </CardHeader>
      <CardContent className="flex flex-col gap-md">
        <div className="grid grid-cols-1 gap-md md:grid-cols-3">
          <div className="flex flex-col gap-xs">
            <span className="text-label-sm font-medium text-on-surface">
              {m.freezeProductLabel}
            </span>
            <CustomSelect
              id="vr-freeze-product"
              ariaLabel={m.freezeProductLabel}
              placeholder={m.freezeProductPlaceholder}
              value={productId}
              options={productOptions}
              onChange={(val) => {
                setProductId(val);
                setSelectedFactIds([]);
              }}
            />
          </div>

          <div className="flex flex-col gap-xs">
            <span className="text-label-sm font-medium text-on-surface">
              {m.freezeMechanismLabel}
            </span>
            <CustomSelect
              id="vr-freeze-mechanism"
              ariaLabel={m.freezeMechanismLabel}
              value={mechanism}
              options={mechanismOptions}
              onChange={handleMechanismChange}
            />
          </div>

          <div className="flex flex-col gap-xs">
            <span className="text-label-sm font-medium text-on-surface">
              {m.freezeComponentLabel}
            </span>
            <CustomSelect
              id="vr-freeze-component"
              ariaLabel={m.freezeComponentLabel}
              value={component}
              options={componentOptions}
              onChange={setComponent}
            />
          </div>
        </div>

        <SurfaceWell className="flex flex-col gap-sm">
          <div className="flex flex-wrap items-center justify-between gap-sm">
            <span className="text-label font-medium text-on-surface">{m.freezeFactsLabel}</span>
            <Link
              to={productId ? `/products/${encodeURIComponent(productId)}` : "/products"}
              className="text-label-sm font-medium text-primary hover:underline"
            >
              {m.freezeNoProductLink}
            </Link>
          </div>
          {facts.length === 0 ? (
            <span className="text-body-sm text-on-surface-body">{m.freezeFactsEmpty}</span>
          ) : (
            <div className="flex flex-col gap-sm">
              {facts.map((fact) => {
                const confirmed = fact.status === "confirmed" || fact.status === "locked";
                return (
                  <div key={fact.id} className="flex flex-wrap items-center justify-between gap-sm">
                    <CustomCheckbox
                      id={`vr-fact-${fact.id}`}
                      checked={selectedFactIds.includes(fact.id)}
                      disabled={!confirmed}
                      onChange={(checked) => toggleFact(fact.id, checked)}
                      label={fact.claim}
                    />
                    {!confirmed ? (
                      <span className="text-caption text-on-surface-body">
                        {m.freezeFactUnconfirmedHint}
                      </span>
                    ) : null}
                  </div>
                );
              })}
            </div>
          )}
        </SurfaceWell>

        <div className="flex justify-end">
          <PrimaryButton
            loading={submitting}
            disabled={!productId || selectedFactIds.length === 0 || submitting}
            onClick={() => void handleFreeze()}
            data-testid="vr-freeze-submit-btn"
          >
            <span>{m.freezeSubmitBtn}</span>
          </PrimaryButton>
        </div>
      </CardContent>
    </Card>
  );
}
