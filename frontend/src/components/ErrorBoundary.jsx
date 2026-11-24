import React from 'react';

export class ErrorBoundary extends React.Component {
  constructor(props) {
    super(props);
    this.state = { hasError: false, error: null, errorInfo: null };
  }

  static getDerivedStateFromError(error) {
    return { hasError: true, error };
  }

  componentDidCatch(error, errorInfo) {
    console.error("ErrorBoundary caught an unhandled error:", error, errorInfo);
    this.setState({ errorInfo });
  }

  render() {
    if (this.state.hasError) {
      return (
        <div className="flex flex-col items-center justify-center min-h-[60vh] p-8 text-center space-y-4">
          <div className="w-16 h-16 rounded-2xl bg-rose-100 text-rose-700 flex items-center justify-center shadow-xs">
            <span className="material-symbols-outlined text-3xl">error</span>
          </div>
          <div className="space-y-1">
            <h2 className="text-xl font-bold text-slate-900">Something went wrong</h2>
            <p className="text-xs text-slate-500">
              An unexpected error occurred while rendering this view.
            </p>
          </div>
          <div className="text-xs text-rose-900 font-mono bg-rose-50/80 p-3.5 rounded-xl border border-rose-200/60 text-left max-w-lg w-full overflow-auto max-h-48 shadow-2xs">
            <div className="font-bold pb-1 text-rose-800">Error Details:</div>
            {this.state.error?.toString()}
            {this.state.errorInfo?.componentStack && (
              <div className="mt-2 text-[10px] text-rose-700/80 whitespace-pre-wrap">
                {this.state.errorInfo.componentStack}
              </div>
            )}
          </div>
          <div className="flex items-center gap-3 pt-2">
            <button
              onClick={() => window.location.reload()}
              className="px-4 py-2 rounded-xl bg-blue-600 text-white text-xs font-bold shadow-xs hover:bg-blue-700 transition-all cursor-pointer active:scale-95"
            >
              Reload Page
            </button>
            <button
              onClick={() => window.location.href = '/tickets'}
              className="px-4 py-2 rounded-xl bg-slate-100 hover:bg-slate-200 text-slate-800 text-xs font-bold border border-slate-300 transition-all cursor-pointer active:scale-95"
            >
              Back to Tickets Queue
            </button>
          </div>
        </div>
      );
    }
    return this.props.children;
  }
}

