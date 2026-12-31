import type { HTMLAttributes, ReactNode } from "react";

import { cn } from "../../lib/utils";

export interface CardProps extends HTMLAttributes<HTMLElement> {
  as?: "section" | "article" | "div";
  interactive?: boolean;
  compact?: boolean;
  children: ReactNode;
}

/**
 * Primary porcelain card (source/DESIGN.md §4).
 * Zero Box-in-Box: charts and primary content sit directly on this white surface.
 */
export function Card({
  as = "section",
  interactive = false,
  compact = false,
  className,
  children,
  ...props
}: CardProps) {
  const Component = as;
  return (
    <Component
      className={cn(
        "min-w-0 rounded-xl border border-border bg-surface text-on-surface shadow-card",
        compact ? "p-lg" : "p-card-padding",
        interactive && "studio-transition-fast transition-colors hover:border-primary",
        className,
      )}
      {...props}
    >
      {children}
    </Component>
  );
}

export function CardHeader({
  className,
  children,
  ...props
}: HTMLAttributes<HTMLDivElement>) {
  return (
    <div
      className={cn("mb-md flex flex-wrap items-center justify-between gap-sm", className)}
      {...props}
    >
      {children}
    </div>
  );
}

export function CardTitle({
  as = "h2",
  className,
  children,
  ...props
}: HTMLAttributes<HTMLHeadingElement> & { as?: "h1" | "h2" | "h3" }) {
  const Heading = as;
  return (
    <Heading className={cn("m-0 text-card-title text-on-surface", className)} {...props}>
      {children}
    </Heading>
  );
}

export function CardContent({
  className,
  children,
  ...props
}: HTMLAttributes<HTMLDivElement>) {
  return (
    <div className={cn("min-w-0", className)} {...props}>
      {children}
    </div>
  );
}

export function CardFooter({
  className,
  children,
  ...props
}: HTMLAttributes<HTMLDivElement>) {
  return (
    <div
      className={cn(
        "mt-md flex flex-wrap items-center justify-between gap-sm border-t border-border pt-md",
        className,
      )}
      {...props}
    >
      {children}
    </div>
  );
}
