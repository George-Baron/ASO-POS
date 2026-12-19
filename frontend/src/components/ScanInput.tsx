import { useEffect, useRef, useState, type FormEvent } from "react";

interface Detector { detect(src: CanvasImageSource): Promise<{ rawValue: string }[]> }
type DetectorCtor = new (opts?: { formats?: string[] }) => Detector;
const detectorCtor = (): DetectorCtor | undefined => (window as unknown as { BarcodeDetector?: DetectorCtor }).BarcodeDetector;

/** Scan or type a code. Three ways in: the box (a paired scanner "types" the code and presses Enter), typing, and the
 *  device camera where the browser can read barcodes (Chrome on Android, recent Safari). Where it cannot, the camera
 *  button is not shown and nothing else changes. */
export default function ScanInput({ label = "Scan or type", onScan, autoFocus = false }: { label?: string; onScan: (code: string) => void; autoFocus?: boolean }) {
  const [value, setValue] = useState(""); const [camera, setCamera] = useState(false); const [err, setErr] = useState("");
  const video = useRef<HTMLVideoElement>(null);
  const canCamera = !!detectorCtor() && !!navigator.mediaDevices?.getUserMedia;

  useEffect(() => {
    if (!camera) return;
    let stop = false; let stream: MediaStream | null = null; let timer = 0;
    (async () => {
      try {
        const Ctor = detectorCtor()!; const det = new Ctor();
        stream = await navigator.mediaDevices.getUserMedia({ video: { facingMode: "environment" } });
        if (stop) { stream.getTracks().forEach((t) => t.stop()); return; }
        const v = video.current; if (!v) return;
        v.srcObject = stream; await v.play().catch(() => undefined);
        const tick = async () => {
          if (stop) return;
          try { const found = await det.detect(v); if (found[0]?.rawValue) { onScan(found[0].rawValue); setCamera(false); return; } } catch { /* keep trying */ }
          timer = window.setTimeout(() => void tick(), 250);
        };
        void tick();
      } catch { setErr("The camera could not be opened. Allow camera access, or type the code."); setCamera(false); }
    })();
    return () => { stop = true; window.clearTimeout(timer); stream?.getTracks().forEach((t) => t.stop()); };
  }, [camera, onScan]);

  function submit(e: FormEvent) { e.preventDefault(); const v = value.trim(); if (v) { onScan(v); setValue(""); } }
  return (
    <div>
      <form onSubmit={submit} aria-label={`${label} form`} style={{ display: "flex", gap: 8, flexWrap: "wrap", alignItems: "end" }}>
        <div style={{ flex: "1 1 200px" }}>
          <label htmlFor="scan-input">{label}</label>
          <input id="scan-input" style={{ width: "100%" }} autoFocus={autoFocus} autoComplete="off" inputMode="text" value={value} onChange={(e) => setValue(e.target.value)} />
        </div>
        <button type="submit">Find</button>
        {canCamera && <button type="button" className="secondary" onClick={() => { setErr(""); setCamera(true); }}>Use camera</button>}
      </form>
      {err && <p role="alert" className="error">{err}</p>}
      {camera && (
        <div role="dialog" aria-label="Camera scanner" className="card" style={{ marginTop: 8 }}>
          <video ref={video} playsInline muted aria-label="Camera view" style={{ width: "100%", maxHeight: "50vh", background: "#000" }} />
          <p><button type="button" className="secondary" onClick={() => setCamera(false)}>Close camera</button></p>
        </div>)}
    </div>
  );
}
