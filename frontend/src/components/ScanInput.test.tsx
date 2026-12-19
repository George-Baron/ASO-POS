import { afterEach, describe, expect, it, vi } from "vitest";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import ScanInput from "./ScanInput";
import { labelTables } from "./TableLabels";

afterEach(() => { vi.unstubAllGlobals(); });

describe("ScanInput", () => {
  it("a paired scanner types a code and presses Enter", async () => {
    const onScan = vi.fn();
    render(<ScanInput onScan={onScan} />);
    await userEvent.setup().type(screen.getByLabelText("Scan or type"), "6001234567890{enter}");
    expect(onScan).toHaveBeenCalledWith("6001234567890");
  });
  it("shows no camera button where the browser cannot read barcodes", () => {
    render(<ScanInput onScan={() => undefined} />);
    expect(screen.queryByRole("button", { name: "Use camera" })).toBeNull();
  });
  it("reads a code from the camera and closes it", async () => {
    const stop = vi.fn();
    vi.stubGlobal("BarcodeDetector", class { async detect() { return [{ rawValue: "CAM-1" }]; } });
    Object.defineProperty(navigator, "mediaDevices", { configurable: true, value: { getUserMedia: async () => ({ getTracks: () => [{ stop }] }) } });
    HTMLMediaElement.prototype.play = vi.fn(async () => undefined);
    const onScan = vi.fn();
    render(<ScanInput onScan={onScan} />);
    await userEvent.setup().click(screen.getByRole("button", { name: "Use camera" }));
    await waitFor(() => expect(onScan).toHaveBeenCalledWith("CAM-1"));
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    expect(stop).toHaveBeenCalled();
  });
  it("says so when the camera is refused, and the box still works", async () => {
    vi.stubGlobal("BarcodeDetector", class { async detect() { return []; } });
    Object.defineProperty(navigator, "mediaDevices", { configurable: true, value: { getUserMedia: async () => { throw new Error("denied"); } } });
    render(<ScanInput onScan={() => undefined} />);
    await userEvent.setup().click(screen.getByRole("button", { name: "Use camera" }));
    expect(await screen.findByRole("alert")).toHaveTextContent(/camera could not be opened/);
    expect(screen.getByLabelText("Scan or type")).toBeInTheDocument();
  });
});

describe("table cell labels for the phone card layout", () => {
  it("copies each header onto its cells, and leaves spanning cells unlabelled", () => {
    document.body.innerHTML = `<table><thead><tr><th>Item</th><th>Qty</th><th><span class="sr-only">Actions</span></th></tr></thead><tbody><tr><td>Milk</td><td>3</td><td><button>x</button></td></tr><tr><td colspan="3">None</td></tr></tbody></table>`;
    labelTables();
    const cells = [...document.querySelectorAll("td")].map((c) => c.getAttribute("data-label"));
    expect(cells).toEqual(["Item", "Qty", "", ""]);
  });
});
