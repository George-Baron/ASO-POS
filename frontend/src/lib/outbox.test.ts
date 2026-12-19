import "fake-indexeddb/auto";
import { cacheGet, cachePut, discard, enqueue, flush, waiting } from "./outbox";

const net = (e: unknown) => e instanceof TypeError;
const refusal = (e: unknown) => (e instanceof Error && e.message.startsWith("refused:") ? e.message : null);

async function clear() { for (const c of await waiting()) await discard(c.id!); }
beforeEach(clear);

it("keeps cached lists", async () => {
  await cachePut("pick", [{ id: 1 }]);
  expect(await cacheGet("pick")).toEqual([{ id: 1 }]);
  expect(await cacheGet("none")).toBeUndefined();
});

it("sends queued work in the order it was made and then empties the outbox", async () => {
  await enqueue({ label: "a", path: "/a/", body: 1 });
  await enqueue({ label: "b", path: "/b/", body: 2 });
  const seen: string[] = [];
  const r = await flush(async (p) => { seen.push(p); }, net, refusal);
  expect(seen).toEqual(["/a/", "/b/"]);
  expect(r).toEqual({ sent: 2, failed: 0, offline: false });
  expect(await waiting()).toEqual([]);
});

it("stops at a network failure and keeps everything not yet sent", async () => {
  await enqueue({ label: "a", path: "/a/", body: 1 });
  await enqueue({ label: "b", path: "/b/", body: 2 });
  const r = await flush(async () => { throw new TypeError("Failed to fetch"); }, net, refusal);
  expect(r.offline).toBe(true);
  expect((await waiting()).map((c) => c.path)).toEqual(["/a/", "/b/"]);
});

it("keeps a refused call with the reason, does not resend it, and carries on with the rest", async () => {
  await enqueue({ label: "bad", path: "/bad/", body: 1 });
  await enqueue({ label: "ok", path: "/ok/", body: 2 });
  const seen: string[] = [];
  const send = async (p: string) => { seen.push(p); if (p === "/bad/") throw new Error("refused: not allowed"); };
  const first = await flush(send, net, refusal);
  expect(first).toEqual({ sent: 1, failed: 1, offline: false });
  const left = await waiting();
  expect(left).toHaveLength(1);
  expect(left[0].error).toBe("refused: not allowed");
  seen.length = 0;
  await flush(send, net, refusal);
  expect(seen).toEqual([]); // the refused call is not sent again until the worker decides
});
