import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { Link } from "react-router-dom";

import { api, type Product } from "../api/client";

type StatusFilter = "all" | "confirmed" | "pending";

const STATUS_FILTERS: Array<{ key: StatusFilter; label: string }> = [
  { key: "all", label: "全部" },
  { key: "confirmed", label: "有已确认事实" },
  { key: "pending", label: "全部待确认" },
];

const CONFIRMED_STATUSES = new Set(["confirmed", "locked"]);

function matchesStatusFilter(product: Product, filter: StatusFilter): boolean {
  if (filter === "confirmed") {
    return product.facts.some((fact) => CONFIRMED_STATUSES.has(fact.status));
  }
  if (filter === "pending") {
    return product.facts.length > 0 && product.facts.every((fact) => fact.status === "proposed");
  }
  return true;
}

function matchesQuery(product: Product, query: string): boolean {
  const haystack = `${product.snapshot.title}\n${product.snapshot.description ?? ""}`.toLowerCase();
  return haystack.includes(query);
}

function formatPrice(snapshot: Product["snapshot"]): string {
  if (!snapshot.price_amount) return "未设置价格";
  if (!snapshot.price_currency) return snapshot.price_amount;
  const amount = Number(snapshot.price_amount);
  if (!Number.isFinite(amount)) return `${snapshot.price_amount} ${snapshot.price_currency}`;
  try {
    return new Intl.NumberFormat("zh-CN", {
      style: "currency",
      currency: snapshot.price_currency,
    }).format(amount);
  } catch {
    return `${snapshot.price_amount} ${snapshot.price_currency}`;
  }
}

export function ProductsPage() {
  const products = useQuery({ queryKey: ["products"], queryFn: api.listProducts });
  const [query, setQuery] = useState("");
  const [statusFilter, setStatusFilter] = useState<StatusFilter>("all");

  const all = products.data ?? [];
  const normalizedQuery = query.trim().toLowerCase();
  const isFiltering = normalizedQuery !== "" || statusFilter !== "all";
  const visible = all.filter(
    (product) =>
      (!normalizedQuery || matchesQuery(product, normalizedQuery)) &&
      matchesStatusFilter(product, statusFilter),
  );

  return (
    <section className="page page-wide">
      <div className="page-heading">
        <div>
          <h1>商品事实</h1>
          <p>先固定证据与事实，再把创意交给 AI。</p>
        </div>
        <Link className="button button-primary" to="/products/new">
          新建商品
        </Link>
      </div>
      {products.isPending && <div className="state-card">正在读取商品…</div>}
      {products.isError && <div className="state-card state-error">商品读取失败，请稍后重试。</div>}
      {products.data?.length === 0 && (
        <div className="empty-state">
          <h2>还没有商品事实</h2>
          <p>手动录入商品，或从公开 Schema.org Product 页面导入。</p>
          <Link className="text-link" to="/products/new">建立第一个商品 →</Link>
        </div>
      )}
      {all.length > 0 && (
        <>
          <label style={{ display: "grid", gap: 9, marginTop: 32, fontSize: 13, fontWeight: 700 }}>
            搜索商品
            <input
              type="search"
              value={query}
              placeholder="按名称或描述搜索"
              onChange={(event) => setQuery(event.target.value)}
              style={{ border: "1px solid #bfc6bd", background: "#fbfbf7", padding: 14 }}
            />
          </label>
          <div className="segmented" aria-label="事实状态筛选" style={{ marginTop: 18 }}>
            {STATUS_FILTERS.map(({ key, label }) => (
              <button
                key={key}
                type="button"
                className={statusFilter === key ? "active" : undefined}
                aria-pressed={statusFilter === key}
                onClick={() => setStatusFilter(key)}
              >
                {label}
              </button>
            ))}
          </div>
          {isFiltering && (
            <p>
              {visible.length} / {all.length} 个商品
            </p>
          )}
          {visible.length === 0 ? (
            <div className="empty-state compact">
              <h2>没有匹配的商品</h2>
              <p>调整搜索词或事实状态筛选后重试。</p>
            </div>
          ) : (
            <div className="product-grid">
              {visible.map((product) => (
                <Link className="product-card" key={product.product_id} to={`/products/${product.product_id}`}>
                  <div className="product-card-index">{product.facts.length} 条事实</div>
                  <h2>{product.snapshot.title}</h2>
                  <p>{product.snapshot.description || "暂无描述"}</p>
                  <div className="product-card-footer">
                    <span>{formatPrice(product.snapshot)}</span>
                    <span>查看事实 →</span>
                  </div>
                </Link>
              ))}
            </div>
          )}
        </>
      )}
    </section>
  );
}
