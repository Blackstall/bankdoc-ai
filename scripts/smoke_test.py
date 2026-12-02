"""Docker smoke test: upload a sample through the internal API, correct a field, export Excel.

    docker exec bankdoc python scripts/smoke_test.py   (run inside the container, where the API listens on 127.0.0.1)
"""

import json
import sys
import urllib.request
import uuid
from pathlib import Path

API = "http://127.0.0.1:8000"


def call(method, path, body=None, headers=None):
    req = urllib.request.Request(API + path, data=body, method=method, headers=headers or {})
    with urllib.request.urlopen(req, timeout=120) as r:
        return r.read(), r.headers.get("content-type", "")


sample = sorted(Path("samples").glob("*invoice*.pdf"))[0]
boundary = uuid.uuid4().hex
body = (f"--{boundary}\r\nContent-Disposition: form-data; name=\"file\"; filename=\"{sample.name}\"\r\n"
        "Content-Type: application/pdf\r\n\r\n").encode() + sample.read_bytes() + f"\r\n--{boundary}--\r\n".encode()
raw, _ = call("POST", "/api/documents", body, {"content-type": f"multipart/form-data; boundary={boundary}"})
doc = json.loads(raw)
res = doc["result"]
print("type:", res["classification"]["doc_type"], "| failed checks:", [c["id"] for c in res["validation"] if c["status"] == "fail"])
assert res["classification"]["doc_type"] == "invoice", res["classification"]
assert res["fields"]["invoice_number"]["value"], res["fields"]
raw, _ = call("POST", f"/api/documents/{doc['id']}/corrections", json.dumps({"fields": {"invoice_number": "INV-SMOKE"}}).encode(),
              {"content-type": "application/json"})
assert json.loads(raw)["result"]["fields"]["invoice_number"]["status"] == "corrected"
xlsx, ctype = call("GET", f"/api/documents/{doc['id']}/export?format=xlsx")
assert xlsx[:2] == b"PK" and "spreadsheetml" in ctype
print("smoke test ok")
sys.exit(0)
