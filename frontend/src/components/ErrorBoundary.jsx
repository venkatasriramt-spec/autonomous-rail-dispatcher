import React from 'react';
import { AlertTriangle, RotateCcw } from 'lucide-react';

export default class ErrorBoundary extends React.Component {
  constructor(props) {
    super(props);
    this.state = { hasError: false, error: null };
  }

  static getDerivedStateFromError(error) {
    return { hasError: true, error };
  }

  render() {
    if (this.state.hasError) {
      return (
        <div style={{ padding: '48px 24px', maxWidth: 620, margin: '48px auto' }} className="glass-panel">
          <div style={{ display: 'flex', alignItems: 'center', gap: 12, color: '#fb7185', marginBottom: 12 }}>
            <AlertTriangle size={24} />
            <h2 style={{ margin: 0, fontSize: 20 }}>UI Render Error</h2>
          </div>
          <p style={{ color: '#94a3b8', fontSize: 14, lineHeight: 1.6 }}>
            {this.state.error?.message || 'An unexpected error occurred while rendering this view.'}
          </p>
          <button
            type="button"
            className="btn btn-primary"
            onClick={() => {
              this.setState({ hasError: false, error: null });
              window.location.reload();
            }}
          >
            <RotateCcw size={15} />
            Reload View
          </button>
        </div>
      );
    }
    return this.props.children;
  }
}
