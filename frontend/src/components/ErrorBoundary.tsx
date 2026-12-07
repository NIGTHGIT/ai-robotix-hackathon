import { Component, type ErrorInfo, type ReactNode } from "react";
import { AlertTriangle } from "lucide-react";
import { Alert, AlertDescription, AlertTitle } from "./ui/alert";
import { Button } from "./ui/button";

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
      <Alert variant="destructive">
        <AlertTriangle />
        <AlertTitle>{this.props.title}</AlertTitle>
        <AlertDescription>
          <p>{this.props.body}</p>
          <Button variant="outline" size="sm" onClick={this.reset} className="mt-2">
            {this.props.retryLabel}
          </Button>
        </AlertDescription>
      </Alert>
    );
  }
}
