import { cva } from "class-variance-authority";

export const primaryButtonVariants = cva(
  "inline-flex items-center justify-center gap-xs rounded-sm font-medium whitespace-nowrap cursor-pointer border border-transparent studio-transition-fast transition-colors disabled:opacity-55 disabled:cursor-not-allowed focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary",
  {
    variants: {
      size: {
        md: "h-btn-height px-md text-label",
        sm: "h-select-height px-tooltip-px text-label-sm",
      },
    },
    defaultVariants: {
      size: "md",
    },
  },
);

export const secondaryButtonVariants = cva(
  "inline-flex items-center justify-center gap-xs rounded-sm font-medium whitespace-nowrap cursor-pointer border studio-transition-fast transition-colors disabled:opacity-55 disabled:cursor-not-allowed focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary",
  {
    variants: {
      variant: {
        default: "bg-surface text-on-surface border-border-strong hover:bg-surface-soft",
        destructive: "bg-risk-soft text-risk border-risk-line hover:bg-surface hover:border-risk",
      },
      size: {
        md: "h-btn-height px-md text-label",
        sm: "h-select-height px-tooltip-px text-label-sm",
      },
    },
    defaultVariants: {
      variant: "default",
      size: "md",
    },
  },
);
