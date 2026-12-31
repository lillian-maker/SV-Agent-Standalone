import { Slot } from "@radix-ui/react-slot";
import type { VariantProps } from "class-variance-authority";
import { Loader2 } from "lucide-react";
import type { ButtonHTMLAttributes, ReactNode } from "react";

import { cn } from "../../lib/utils";
import { primaryButtonVariants, secondaryButtonVariants } from "./buttonVariants";

export interface PrimaryButtonProps
  extends ButtonHTMLAttributes<HTMLButtonElement>,
    VariantProps<typeof primaryButtonVariants> {
  asChild?: boolean;
  loading?: boolean;
  children: ReactNode;
}

export function PrimaryButton({
  className,
  size,
  asChild = false,
  loading = false,
  disabled,
  type = "button",
  children,
  ...props
}: PrimaryButtonProps) {
  if (asChild) {
    return (
      <Slot
        className={cn(
          primaryButtonVariants({ size }),
          "bg-primary text-on-primary hover:bg-primary-hover active:bg-primary-active",
          className,
        )}
        {...props}
      >
        {children}
      </Slot>
    );
  }

  return (
    <button
      type={type}
      disabled={disabled || loading}
      aria-busy={loading || undefined}
      className={cn(
        primaryButtonVariants({ size }),
        "bg-primary text-on-primary hover:bg-primary-hover active:bg-primary-active disabled:border-comp-neutral-mid disabled:bg-comp-neutral-soft disabled:text-on-surface-body disabled:opacity-75 disabled:hover:bg-comp-neutral-soft disabled:active:bg-comp-neutral-soft",
        className,
      )}
      {...props}
    >
      {loading ? <Loader2 className="h-4 w-4 shrink-0 animate-spin" aria-hidden="true" /> : null}
      {children}
    </button>
  );
}

export interface SecondaryButtonProps
  extends ButtonHTMLAttributes<HTMLButtonElement>,
    VariantProps<typeof secondaryButtonVariants> {
  asChild?: boolean;
  loading?: boolean;
  children: ReactNode;
}

export function SecondaryButton({
  className,
  variant = "default",
  size,
  asChild = false,
  loading = false,
  disabled,
  type = "button",
  children,
  ...props
}: SecondaryButtonProps) {
  if (asChild) {
    return (
      <Slot
        className={cn(secondaryButtonVariants({ variant, size }), className)}
        {...props}
      >
        {children}
      </Slot>
    );
  }

  return (
    <button
      type={type}
      disabled={disabled || loading}
      aria-busy={loading || undefined}
      className={cn(secondaryButtonVariants({ variant, size }), className)}
      {...props}
    >
      {loading ? <Loader2 className="h-4 w-4 shrink-0 animate-spin" aria-hidden="true" /> : null}
      {children}
    </button>
  );
}
