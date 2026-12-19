# Step 5 report: responsive layouts and device checks (doc 33)

## Built
- **Breakpoints** phone up to 600, tablet 601-1024, desktop over 1024.
- **Shell**: below 1024px the sidebar becomes a menu drawer (Menu button, dark backdrop, Escape closes, hidden from keyboard and screen readers while closed). Desktop collapse button unchanged.
- **Tables**: below 600px every table becomes a list of cards with each cell labelled by its column; wide tables on larger screens scroll inside their own box with the first column pinned; the page itself no longer scrolls sideways (the till cart was fixed for this).
- **Forms** stack to one column on phones. **Touch**: buttons, inputs, selects, tabs, nav and top-bar links are at least 44px below 1024px and on touch screens.
- **Till**: search above cart on tablets and phones so the cart has the full width. Quantity and money boxes already use the numeric keyboard.
- **Scanning**: `ScanInput` takes a paired scanner (types and presses Enter), typing, or the device camera where the browser can read barcodes; refused camera is explained.
- **Accessibility fixes found by the check**: pending/approved/rejected badge text, green and red buttons, and dark-mode button text now meet contrast; top-bar links and the bell are large enough.
- **Print**: menus, bars and buttons never print; a separate A4 document style (`.print-doc`) with named pages, so receipts stay 80 mm.
- **PWA**: update prompt from Step 4.

## Tests
| | Passed | Failed | Not run |
|---|---|---|---|
| Frontend vitest | 267 | 0 | |
| `tsc -b`, build | clean | | |
| oxlint | warnings only | | |
| Browser check (`npm run check:responsive`, Chromium): till with an item in the cart, table page, form, approvals, dashboard at 360, 768, 1024, 1440 | 20 of 20 screens pass: no sideways scroll, no overlapping controls, touch targets 44px up to 1024, axe WCAG A/AA no critical or serious; also menu open/close, phone table cards, print hides the shell | 0 (after the fixes above; the first runs failed on overflow, contrast and small targets) | |

Backend not changed in this step (957 passed in Step 4).

**Not run — the user must do these on real devices and report**: one Android phone, one tablet, Safari on a Mac or iPad, one receipt printer (80 mm). Also not run: Safari/WebKit/Firefox in the sandbox, 200 percent zoom, a keyboard-only walk-through, camera scanning on a real phone.

## Commands
```
cd frontend
npm install
npx playwright install chromium      # once, on your machine
npm run check:responsive             # writes screenshots to frontend/e2e/out
```

## Gaps
KNOWN-GAPS 256-260.
