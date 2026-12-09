#!/usr/bin/env python3
"""Purpose: upload one file to the public downloads bucket (MEGA S4 `suff-public`) and verify it
through https://storage.sufficit.com.br/<key>. Standard library only (SigV4, path-style PUT).

Usage:   mega-public-put.py LOCAL_FILE KEY [--content-type TYPE] [--cache-control VALUE]
                          [--content-disposition VALUE] [--no-verify]
Credentials: MEGA_PUBLIC_ACCESS_KEY_ID / MEGA_PUBLIC_SECRET_ACCESS_KEY, or the file in
         MEGA_PUBLIC_CREDENTIALS (default ~/.config/sufficit/mega-public-publisher.env, mode 0600,
         lines KEY=VALUE). Identity public-publisher: list/read/write, no delete
         (Vault global infra/mega-s4/public-publisher/*).
Source: sufficit-ai-genius/scripts/mega-public-put.py (keep copies in sync).
Last modified: 2026-12-09
"""
import argparse, datetime, hashlib, hmac, os, pathlib, stat, sys, urllib.parse, urllib.request

HOST = "s3.g.megas4.com"
REGION = "us-east-1"
BUCKET = os.environ.get("MEGA_PUBLIC_BUCKET", "suff-public")
PUBLIC_BASE = os.environ.get("PUBLIC_DOWNLOADS_BASE", "https://storage.sufficit.com.br")


def credentials():
    key, secret = os.environ.get("MEGA_PUBLIC_ACCESS_KEY_ID"), os.environ.get("MEGA_PUBLIC_SECRET_ACCESS_KEY")
    if key and secret:
        return key, secret
    path = pathlib.Path(os.environ.get("MEGA_PUBLIC_CREDENTIALS",
                                       pathlib.Path.home() / ".config/sufficit/mega-public-publisher.env"))
    if not path.is_file():
        sys.exit(f"missing MEGA credentials (env or {path})")
    if path.stat().st_mode & (stat.S_IRWXG | stat.S_IRWXO):
        sys.exit(f"refusing insecure credentials file: {path}")
    values = dict(line.split("=", 1) for line in path.read_text().splitlines() if "=" in line)
    return values["MEGA_PUBLIC_ACCESS_KEY_ID"].strip(), values["MEGA_PUBLIC_SECRET_ACCESS_KEY"].strip()


def sign(key, msg):
    return hmac.new(key, msg.encode(), hashlib.sha256).digest()


def put(local, key, content_type, cache_control, disposition=None):
    access, secret = credentials()
    digest = hashlib.sha256()
    with open(local, "rb") as source:
        for chunk in iter(lambda: source.read(1 << 20), b""):
            digest.update(chunk)
    payload_hash, size = digest.hexdigest(), os.path.getsize(local)
    now = datetime.datetime.now(datetime.timezone.utc)
    amz_date, day = now.strftime("%Y%m%dT%H%M%SZ"), now.strftime("%Y%m%d")
    path = "/" + BUCKET + "/" + "/".join(urllib.parse.quote(part, safe="") for part in key.split("/"))
    headers = {"cache-control": cache_control, "content-length": str(size), "content-type": content_type,
               "host": HOST, "x-amz-content-sha256": payload_hash, "x-amz-date": amz_date}
    if disposition:
        headers["content-disposition"] = disposition
    signed = ";".join(sorted(headers))
    canonical = "\n".join(["PUT", path, "", "".join(f"{k}:{headers[k]}\n" for k in sorted(headers)), signed, payload_hash])
    scope = f"{day}/{REGION}/s3/aws4_request"
    to_sign = "\n".join(["AWS4-HMAC-SHA256", amz_date, scope, hashlib.sha256(canonical.encode()).hexdigest()])
    signing_key = sign(sign(sign(sign(("AWS4" + secret).encode(), day), REGION), "s3"), "aws4_request")
    signature = hmac.new(signing_key, to_sign.encode(), hashlib.sha256).hexdigest()
    request_headers = {k: v for k, v in headers.items() if k != "host"}
    request_headers["Authorization"] = f"AWS4-HMAC-SHA256 Credential={access}/{scope}, SignedHeaders={signed}, Signature={signature}"
    with open(local, "rb") as body:
        request = urllib.request.Request(f"https://{HOST}{path}", data=body, method="PUT", headers=request_headers)
        with urllib.request.urlopen(request, timeout=900) as response:
            if response.status != 200:
                sys.exit(f"PUT {key}: HTTP {response.status}")
    return payload_hash, size


def verify(key, payload_hash, size):
    url = PUBLIC_BASE + "/" + urllib.parse.quote(key)
    digest, total = hashlib.sha256(), 0
    with urllib.request.urlopen(urllib.request.Request(url, headers={"Cache-Control": "no-cache"}), timeout=900) as response:
        for chunk in iter(lambda: response.read(1 << 20), b""):
            digest.update(chunk)
            total += len(chunk)
    if total != size or digest.hexdigest() != payload_hash:
        sys.exit(f"verification failed for {url}: {total} bytes, sha256 {digest.hexdigest()}")


def main():
    parser = argparse.ArgumentParser(description="Upload a public download to MEGA S4.")
    parser.add_argument("local")
    parser.add_argument("key")
    parser.add_argument("--content-type", default="application/octet-stream")
    parser.add_argument("--cache-control", default="no-store,max-age=0")
    parser.add_argument("--content-disposition")
    parser.add_argument("--no-verify", action="store_true")
    args = parser.parse_args()
    key = args.key.lstrip("/")
    if not key or ".." in key.split("/"):
        sys.exit("invalid key")
    payload_hash, size = put(args.local, key, args.content_type, args.cache_control, args.content_disposition)
    if not args.no_verify:
        verify(key, payload_hash, size)
    print(f"mega: {key} {size} bytes sha256 {payload_hash}")


if __name__ == "__main__":
    main()
