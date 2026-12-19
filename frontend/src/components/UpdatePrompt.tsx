import { useEffect, useState } from "react";

/** Shows "A new version is ready" when the service worker has one waiting. The person chooses when to update. */
export default function UpdatePrompt() {
  const [worker, setWorker] = useState<{ postMessage: (m: unknown) => void } | null>(null);
  useEffect(() => {
    const on = (e: Event) => setWorker((e as CustomEvent).detail);
    window.addEventListener("aso-update-ready", on);
    return () => window.removeEventListener("aso-update-ready", on);
  }, []);
  if (!worker) return null;
  return (
    <div role="status" className="card" style={{ position: "fixed", bottom: 12, left: 12, right: 12, zIndex: 50, display: "flex", gap: 12, alignItems: "center" }}>
      <span style={{ flex: 1 }}>A new version is ready. Finish what you are doing, then update.</span>
      <button onClick={() => worker.postMessage("SKIP_WAITING")}>Update now</button>
      <button className="secondary" onClick={() => setWorker(null)}>Later</button>
    </div>
  );
}
