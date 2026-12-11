import React from "react";
import ReactDOM from "react-dom/client";
import StudentApp from "./StudentApp.jsx";
import "../styles.css";
import "./student.css";

ReactDOM.createRoot(document.getElementById("root")).render(
  <React.StrictMode>
    <StudentApp />
  </React.StrictMode>
);
