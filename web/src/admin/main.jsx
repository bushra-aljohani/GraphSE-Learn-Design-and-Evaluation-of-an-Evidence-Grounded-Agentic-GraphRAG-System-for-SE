import React from "react";
import ReactDOM from "react-dom/client";
import AdminApp from "./AdminApp.jsx";
import AdminErrorBoundary from "./AdminErrorBoundary.jsx";
import AdminAuthGate from "./AdminAuthGate.jsx";
import "../shared/theme-tokens.css";
import "../shared/charts.css";
import "./admin.css";

ReactDOM.createRoot(document.getElementById("root")).render(
  <React.StrictMode>
    <AdminErrorBoundary><AdminAuthGate>{({email,signOut})=><AdminApp adminEmail={email} onSignOut={signOut}/>}</AdminAuthGate></AdminErrorBoundary>
  </React.StrictMode>
);
