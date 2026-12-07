import type { CSSProperties } from "react";
import { Toaster as Sonner, type ToasterProps } from "sonner";

interface Props extends ToasterProps {
  theme?: "light" | "dark";
}

function Toaster({ theme = "light", ...props }: Props) {
  return (
    <Sonner
      theme={theme}
      className="toaster group"
      style={
        {
          "--normal-bg": "var(--popover)",
          "--normal-text": "var(--popover-foreground)",
          "--normal-border": "var(--border)",
        } as CSSProperties
      }
      {...props}
    />
  );
}

export { Toaster };
