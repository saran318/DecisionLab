import React from "react";

type ErrorBoundaryProps = {
  children: React.ReactNode;
  fallbackTitle?: string;
  fallbackMessage?: string;
  resetKey?: string;
};

type ErrorBoundaryState = {
  hasError: boolean;
  errorMessage: string;
};

export class ErrorBoundary extends React.Component<ErrorBoundaryProps, ErrorBoundaryState> {
  constructor(props: ErrorBoundaryProps) {
    super(props);
    this.state = { hasError: false, errorMessage: "" };
  }

  static getDerivedStateFromError(error: Error): ErrorBoundaryState {
    return {
      hasError: true,
      errorMessage: error?.message || "An unexpected rendering error occurred.",
    };
  }

  componentDidUpdate(prevProps: ErrorBoundaryProps) {
    if (this.state.hasError && prevProps.resetKey !== this.props.resetKey) {
      this.setState({ hasError: false, errorMessage: "" });
    }
  }

  handleReset = () => {
    this.setState({ hasError: false, errorMessage: "" });
  };

  render() {
    if (this.state.hasError) {
      return (
        <div className="error-boundary-panel" role="alert">
          <p className="eyebrow">Recovery mode</p>
          <h2>{this.props.fallbackTitle || "This view encountered an error."}</h2>
          <p>{this.props.fallbackMessage || "Your local decision draft is safe and preserved."}</p>
          {this.state.errorMessage && <p className="error-boundary-detail">{this.state.errorMessage}</p>}
          <div className="workspace-header-actions">
            <button type="button" className="workspace-utility-btn" onClick={this.handleReset}>
              Try again
            </button>
            <button
              type="button"
              className="continue-control"
              onClick={() => window.location.assign("/workspace")}
            >
              Return to Workspace
            </button>
          </div>
        </div>
      );
    }
    return this.props.children;
  }
}
