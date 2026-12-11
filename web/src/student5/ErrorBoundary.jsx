import React from "react";

export default class ErrorBoundary extends React.Component {
  constructor(props) { super(props); this.state = { error: null }; }
  static getDerivedStateFromError(error) { return { error }; }
  componentDidCatch(error, info) { this.props.onError?.(`${error.message}\n${info.componentStack}`); }
  render() {
    if (!this.state.error) return this.props.children;
    return <main className="s5h-fatal" role="alert">
      <div className="s5h-fatal-card">
        <span className="s5h-eyebrow">Something did not load correctly</span>
        <h1>This screen needs a refresh</h1>
        <p>Your saved progress is still in the database. The page received data it could not display.</p>
        <details><summary>Technical details</summary><pre>{this.state.error.message}</pre></details>
        <div className="s5h-actions"><button className="s4-primary" onClick={() => this.setState({ error: null })}>Try this screen again</button><button className="s4-ghost" onClick={() => window.location.reload()}>Reload application</button></div>
      </div>
    </main>;
  }
}
