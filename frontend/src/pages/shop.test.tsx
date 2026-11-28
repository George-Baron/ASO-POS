import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { ShopOrderPage, ShopPage } from "./shop";

const cat = { company: "Aso Stores", currency: "NGN", vat_included_in_price: false, products: [
  { variant: 1, sku: "R1", name: "Rice 1kg", description: "", unit: "kg", price: "100.0000", tax_rate: "7.5", in_stock: true, max_quantity: "2" },
  { variant: 2, sku: "G1", name: "Garri", description: "", unit: "kg", price: "50.0000", tax_rate: "0", in_stock: false, max_quantity: "0" }] };
afterEach(() => vi.unstubAllGlobals());

it("shows the shop, caps the cart at stock, hides out-of-stock buying and posts the cart to checkout", async () => {
  const calls: { url: string; body?: any }[] = [];
  const assign = vi.fn(); vi.stubGlobal("location", { ...window.location, assign, search: "" });
  document.cookie = "csrftoken=t";
  vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
    calls.push({ url, body: init?.body ? JSON.parse(String(init.body)) : undefined });
    if (init?.method === "POST") return new Response(JSON.stringify({ order: "WEB-1", token: "t", payment_url: "https://pay.test/x", total: "215" }), { status: 201 });
    return new Response(JSON.stringify(cat));
  }));
  const u = userEvent.setup();
  render(<ShopPage company="A" />);
  await screen.findByText("Rice 1kg");
  expect(screen.getByText("Out of stock")).toBeInTheDocument();
  for (let i = 0; i < 5; i++) await u.click(screen.getByRole("button", { name: "Add Rice 1kg" }));
  expect(screen.getByLabelText("Quantity of Rice 1kg")).toHaveTextContent("2"); // never more than is in stock
  expect(screen.getByText(/Total/)).toHaveTextContent("215"); // 2 × 100 plus 7.5% VAT, shown before paying
  await u.click(screen.getByRole("button", { name: "Checkout" }));
  await u.type(screen.getByLabelText("Name *"), "Ada"); await u.type(screen.getByLabelText("Phone *"), "08031234567");
  await u.type(screen.getByLabelText("E-mail *"), "a@b.co"); await u.type(screen.getByLabelText("Delivery address *"), "1 Market Road");
  await u.click(screen.getByRole("button", { name: "Pay with Paystack" }));
  await waitFor(() => expect(assign).toHaveBeenCalledWith("https://pay.test/x"));
  const post = calls.find((c) => c.body)!;
  expect(post.url).toBe("/api/v1/store/A/checkout/");
  expect(post.body.lines).toEqual([{ variant: 1, quantity: "2" }]); // quantities only: the server re-prices
  expect(post.body.lines[0].price).toBeUndefined();
});

it("the order page shows paid state from the server, and a clear error for a bad link", async () => {
  vi.stubGlobal("fetch", vi.fn(async () => new Response(JSON.stringify({ reference: "WEB/00001", status: "paid", status_label: "Paid", total: "215.0000", currency: "NGN", paid: true, lines: [{ name: "Rice 1kg", quantity: "2.0000", unit_price: "100", amount: "215" }] }))));
  const { unmount } = render(<ShopOrderPage company="A" reference="r" />);
  expect(await screen.findByText(/Payment received/)).toBeInTheDocument();
  unmount();
  vi.stubGlobal("fetch", vi.fn(async () => new Response(JSON.stringify({ detail: "We could not find that order." }), { status: 404 })));
  render(<ShopOrderPage company="A" reference="r" />);
  expect(await screen.findByRole("alert")).toHaveTextContent("could not find");
});
