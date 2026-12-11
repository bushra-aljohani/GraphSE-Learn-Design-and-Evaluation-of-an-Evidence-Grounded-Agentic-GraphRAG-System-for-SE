import React from "react";
import ReactDOM from "react-dom/client";
import App from "./App.jsx";
import ErrorBoundary from "./ErrorBoundary.jsx";
import "../shared/theme-tokens.css";
import "../shared/charts.css";
import "../student3/student3.css";
import "../student4/student4.css";
import "./student5.css";
import "./student5h.css";
import "./student6.css";

ReactDOM.createRoot(document.getElementById("root")).render(
  <React.StrictMode><ErrorBoundary><App /></ErrorBoundary></React.StrictMode>
);
