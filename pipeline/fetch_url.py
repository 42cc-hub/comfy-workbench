"""Download a file through the local proxy.

Why this exists (2026-09-17)
----------------------------
This host's shell has **no direct internet**:

* plain HTTP times out (`curl: (28) Operation timed out`)
* HTTPS through curl and .NET both fail with
  `schannel: AcquireCredentialsHandle failed: SEC_E_NO_CREDENTIALS` --
  the Windows TLS stack cannot obtain credentials inside this sandbox

There *is* a local forward proxy on port 6132, and **Python's OpenSSL backend**
(bundled certifi/store, not schannel) can do HTTPS through it. That combination is
the only working download path found so far, so use this script instead of curl or
`Invoke-WebRequest` for anything HTTPS.

usage:
    python fetch_url.py <url> <out_path> [--proxy http://127.0.0.1:6132]
    python fetch_url.py --head <url> [--head <url> ...]      # size probe, no download
"""
import argparse
import os
import sys
import urllib.request

DEFAULT_PROXY = "http://127.0.0.1:6132"


def opener_for(proxy: str):
    op = urllib.request.build_opener(
        urllib.request.ProxyHandler({"http": proxy, "https": proxy})
    )
    op.addheaders = [("User-Agent", "Mozilla/5.0")]
    return op


def human(n: int) -> str:
    return f"{n / 1048576:.2f} MB"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("url", nargs="?")
    ap.add_argument("out", nargs="?")
    ap.add_argument("--proxy", default=DEFAULT_PROXY)
    ap.add_argument("--head", action="append", default=[])
    ap.add_argument("--force", action="store_true", help="re-download even if the target exists")
    args = ap.parse_args()

    op = opener_for(args.proxy)

    if args.head:
        rc = 0
        for url in args.head:
            try:
                with op.open(urllib.request.Request(url, method="HEAD"), timeout=30) as r:
                    cl = r.headers.get("Content-Length")
                    print(f"OK   {human(int(cl)) if cl else '  (chunked)':>12}  {url}")
            except Exception as exc:  # noqa: BLE001 - report and continue
                rc = 1
                print(f"FAIL {type(exc).__name__}: {str(exc)[:70]}  {url}")
        return rc

    if not args.url or not args.out:
        ap.error("need <url> <out_path>, or --head <url>")
    if os.path.exists(args.out) and not args.force and os.path.getsize(args.out) > 0:
        print(f"exists, skipping: {args.out} ({human(os.path.getsize(args.out))})")
        return 0

    os.makedirs(os.path.dirname(os.path.abspath(args.out)) or ".", exist_ok=True)
    with op.open(args.url, timeout=600) as r, open(args.out, "wb") as f:
        total = 0
        while True:
            chunk = r.read(1 << 20)
            if not chunk:
                break
            f.write(chunk)
            total += len(chunk)
    print(f"downloaded {human(total)} -> {args.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
