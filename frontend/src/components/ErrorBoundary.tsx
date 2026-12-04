import React from 'react';

interface State {
  hasError: boolean;
  message: string;
}

export class ErrorBoundary extends React.Component<{ children: React.ReactNode }, State> {
  state: State = { hasError: false, message: '' };

  static getDerivedStateFromError(error: Error): State {
    return {
      hasError: true,
      message: error?.message || 'An unexpected UI error occurred.',
    };
  }

  render() {
    if (this.state.hasError) {
      return (
        <div className="app-shell">
          <main className="main-content">
            <div className="card" role="alert" style={{ maxWidth: '560px', margin: '3rem auto', textAlign: 'center' }}>
              <h2 style={{ marginBottom: '0.6rem' }}>StackForge encountered an unexpected error</h2>
              <p className="muted" style={{ marginBottom: '1.1rem' }}>
                {this.state.message}
              </p>
              <button
                type="button"
                className="btn btn-primary"
                onClick={() => window.location.reload()}
              >
                Reload Application
              </button>
            </div>
          </main>
        </div>
      );
    }
    return this.props.children;
  }
}
