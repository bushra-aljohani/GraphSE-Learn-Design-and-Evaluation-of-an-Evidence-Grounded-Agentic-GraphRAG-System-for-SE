import React, { useState } from "react";

export default function SearchBar({ onTrace, loading, studentId, onStudentIdChange }) {
  const [value, setValue] = useState("coupling");

  function submit(e) {
    e.preventDefault();
    if (value.trim()) onTrace(value.trim());
  }

  return (
    <form className="search-bar" onSubmit={submit}>
      <input
        type="text"
        value={value}
        onChange={(e) => setValue(e.target.value)}
        placeholder="Ask about a Software Engineering concept, e.g. coupling"
      />
      <input
        type="text"
        className="student-id-input"
        value={studentId}
        onChange={(e) => onStudentIdChange(e.target.value)}
        placeholder="student id (optional - colors nodes by their mastery)"
      />
      <button type="submit" disabled={loading}>
        {loading ? "Tracing…" : "Trace"}
      </button>
    </form>
  );
}
