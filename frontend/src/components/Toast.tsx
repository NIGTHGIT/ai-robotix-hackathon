import { CheckCircle2, Info, XCircle } from "lucide-react";

export type ToastKind = "info" | "success" | "error";

export interface ToastItem {
  id: number;
  message: string;
  kind: ToastKind;
}

/** Fixed toast stack; the host announces politely to screen readers. */
export function ToastHost({ toasts }: { toasts: ToastItem[] }) {
  return (
    <div
      aria-live="polite"
      aria-atomic="false"
      className="pointer-events-none fixed right-4 bottom-14 z-[60] flex w-[min(92vw,380px)] flex-col gap-2"
    >
      {toasts.map((toast) => {
        const Icon = toast.kind === "success" ? CheckCircle2 : toast.kind === "error" ? XCircle : Info;
        const tone =
          toast.kind === "success"
            ? "border-emerald-500/30 text-emerald-700 dark:text-emerald-300"
            : toast.kind === "error"
              ? "border-rose-500/30 text-rose-700 dark:text-rose-300"
              : "border-slate-700/20 text-slate-800 dark:text-slate-200";
        return (
          <div
            key={toast.id}
            role={toast.kind === "error" ? "alert" : "status"}
            className={`pointer-events-auto flex items-start gap-2 rounded-xl border bg-white px-3.5 py-2.5 text-xs font-semibold shadow-lg dark:bg-slate-900 ${tone}`}
          >
            <Icon className="mt-0.5 h-3.5 w-3.5 shrink-0" aria-hidden="true" />
            <span className="leading-snug">{toast.message}</span>
          </div>
        );
      })}
    </div>
  );
}
