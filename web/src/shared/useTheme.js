import { useEffect, useState } from "react";

// Shared by student v3 and admin v2 - sets data-theme on <html> and
// persists the choice per-browser. Default is always "light".
export function useTheme(storageKey) {
  const [theme, setTheme] = useState(() => {
    try { return localStorage.getItem(storageKey) || "light"; } catch { return "light"; }
  });
  useEffect(() => {
    document.documentElement.setAttribute("data-theme", theme);
    try { localStorage.setItem(storageKey, theme); } catch { /* per-viewer convenience only */ }
  }, [theme, storageKey]);
  return [theme, setTheme];
}
