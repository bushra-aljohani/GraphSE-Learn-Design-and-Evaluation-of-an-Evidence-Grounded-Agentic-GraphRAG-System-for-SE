import React from "react";
export default class AdminErrorBoundary extends React.Component{
  constructor(props){super(props);this.state={error:null};}
  static getDerivedStateFromError(error){return{error};}
  componentDidCatch(error,info){console.error("Admin render failure",error,info);}
  render(){if(!this.state.error)return this.props.children;return <main className="app"><div className="error-banner"><h2>Admin page could not render</h2><p>{this.state.error.message}</p><button className="ghost" onClick={()=>this.setState({error:null})}>Retry</button></div></main>;}
}
