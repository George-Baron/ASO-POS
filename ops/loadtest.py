#!/usr/bin/env python3
"""Small load test using only the standard library. Signs in once per simulated user, then repeats read requests and reports timings.

Usage: python ops/loadtest.py --base http://127.0.0.1:8000 --email you@x.com --password '...' --company 1 --users 10 --seconds 30
It only reads (customers, dashboard, variants). Run it against a copy or a quiet period, never against the live shop at its busiest.
The numbers describe the machine you run it against, so repeat it on the real host. Sandbox numbers are not a promise for production."""
import argparse
import http.cookiejar
import json
import statistics
import threading
import time
import urllib.request


def client(base, email, password):
    jar = http.cookiejar.CookieJar()
    op = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar))
    op.open(base + "/api/v1/auth/csrf/").read()
    tok = next((c.value for c in jar if c.name == "csrftoken"), "")
    req = urllib.request.Request(base + "/api/v1/auth/login/", data=json.dumps({"email": email, "password": password}).encode(),
                                 headers={"Content-Type": "application/json", "X-CSRFToken": tok, "Referer": base + "/"})
    op.open(req).read()
    return op


def worker(base, args, paths, out, stop):
    try:
        op = client(base, args.email, args.password)
    except Exception as e:  # noqa: BLE001
        out.append(("login", 0, 0.0, str(e)[:80]))
        return
    i = 0
    while time.time() < stop:
        p = paths[i % len(paths)]
        i += 1
        t = time.perf_counter()
        try:
            code = op.open(base + p).status
        except urllib.error.HTTPError as e:
            code = e.code
        except Exception:  # noqa: BLE001
            code = 0
        out.append((p, code, time.perf_counter() - t, ""))


def main():
    a = argparse.ArgumentParser()
    a.add_argument("--base", required=True); a.add_argument("--email", required=True); a.add_argument("--password", required=True)
    a.add_argument("--company", type=int, default=1); a.add_argument("--users", type=int, default=10); a.add_argument("--seconds", type=int, default=30)
    args = a.parse_args()
    c = args.company
    paths = [f"/api/v1/customers/customers/?company={c}", f"/api/v1/reports/dashboard/?company={c}", "/api/v1/variants/?page_size=50", f"/api/v1/documents/?company={c}"]
    out: list = []
    stop = time.time() + args.seconds
    ts = [threading.Thread(target=worker, args=(args.base, args, paths, out, stop)) for _ in range(args.users)]
    t0 = time.time()
    [t.start() for t in ts]
    [t.join() for t in ts]
    el = time.time() - t0
    ok = [o for o in out if 200 <= o[1] < 300]
    bad = [o for o in out if not 200 <= o[1] < 300]
    lat = sorted(o[2] for o in ok)
    pct = lambda p: lat[min(len(lat) - 1, int(len(lat) * p))] * 1000 if lat else 0  # noqa: E731
    print(f"users={args.users} seconds={el:.0f} requests={len(out)} ok={len(ok)} failed={len(bad)} rate={len(out)/el:.1f}/s")
    print(f"latency ms: median={pct(.5):.0f} p95={pct(.95):.0f} p99={pct(.99):.0f} max={(lat[-1]*1000 if lat else 0):.0f}")
    for code in sorted({o[1] for o in bad}):
        print(f"  status {code}: {sum(1 for o in bad if o[1] == code)}; sample {next(o for o in bad if o[1] == code)[3] or next(o for o in bad if o[1] == code)[0]}")


if __name__ == "__main__":
    main()
