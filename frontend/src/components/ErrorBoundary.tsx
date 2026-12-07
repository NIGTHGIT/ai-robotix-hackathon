import { Component, type ErrorInfo, type ReactNode } from "react";

interface Props {
  children: ReactNode;
  title: string;
  body: string;
  retryLabel: string;
  onRetry?: () => void;
}

interface State {
  hasError: boolean;
}

/** Catches render errors in a view so the app never shows a blank screen. */
export class ErrorBoundary extends Component<Props, State> {
  state: State = { hasError: false };

  static getDerivedStateFromError(): State {
    return { hasError: true };
  }

  componentDidCatch(error: Error, info: ErrorInfo) {
    console.error("View crashed:", error, info.componentStack);
  }

  private reset = () => {
    this.setState({ hasError: false });
    this.props.onRetry?.();
  };

  render() {
    if (!this.state.hasError) return this.props.children;
    return (
      <div role="alert" className="rounded-xl border border-rose-500/30 bg-rose-500/5 p-6">
        <h2 className="text-base font-bold text-rose-700 dark:text-rose-300">{this.props.title}</h2>
        <p className="mt-1 text-sm text-slate-600 dark:text-slate-400">{this.props.body}</p>
        <button
          type="button"
          onClick={this.reset}
          className="mt-3 rounded-lg bg-blue-600 px-3.5 py-1.5 text-xs font-semibold text-white hover:bg-blue-700 dark:bg-blue-500 dark:text-slate-950"
        >
          {this.props.retryLabel}
        </button>
      </div>
    );
  }
}
