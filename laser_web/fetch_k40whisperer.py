"""Download K40 Whisperer 0.71's source (GPL-3.0, by Scorch) into vendor/.

The web UI reuses its laser code, so this exact version is pinned and checksum-verified.
The server calls this automatically on first run. Manual use, e.g. offline:
    uv run laser_web/fetch_k40whisperer.py [already-downloaded.zip]
"""
import hashlib
import io
import os
import sys
import urllib.request
import zipfile

URL = "https://www.scorchworks.com/K40whisperer/K40_Whisperer-0.71_src.zip"
SHA256 = "f0294f61ae2e1baeb6bde74cbd209d001e436ecdd5d2a9f2b28b9f0087eb0986"
VENDOR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "vendor")


def main(zip_path=None):
    target = os.path.join(VENDOR, "K40_Whisperer-0.71_src")
    if os.path.isfile(os.path.join(target, "k40_whisperer.py")):
        print("Already present:", os.path.abspath(target))
        return
    if zip_path:
        with open(zip_path, "rb") as f:
            data = f.read()
    else:
        import ssl
        import certifi
        print("Downloading K40 Whisperer 0.71 source from", URL)
        try:
            ctx = ssl.create_default_context(cafile=certifi.where())
            with urllib.request.urlopen(URL, timeout=60, context=ctx) as r:
                data = r.read()
        except urllib.error.URLError as e:
            raise SystemExit(f"Download failed: {e.reason}\n"
                             f"Download {URL} in a browser, then run:\n"
                             f"  uv run laser_web/fetch_k40whisperer.py path/to/K40_Whisperer-0.71_src.zip")
    digest = hashlib.sha256(data).hexdigest()
    if digest != SHA256:
        raise SystemExit(f"Checksum mismatch: got {digest}, expected {SHA256}. Not extracting.")
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        z.extractall(VENDOR)  # zipfile strips absolute paths and '..' components
    print("Extracted to", os.path.abspath(target))


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else None)
