"""Add the mock company's business terms (business-terms.json) to OpsPilot.

Business terms tell the AI what words like "revenue" mean. They live in
Administration > Business terms and belong to one schema, so this script signs
in, finds the schema by name and creates each term that does not exist yet.

    python load_business_terms.py --schema "Acme Retail (mock)" --email you@example.com

Standard library only. The password is asked for and never stored.
"""

from __future__ import annotations

import argparse
import getpass
import json
import sys
import urllib.error
import urllib.request
from pathlib import Path


def call(base: str, method: str, path: str, token: str | None = None, body: object | None = None) -> dict:
    data = json.dumps(body).encode() if body is not None else None
    request = urllib.request.Request(base + path, data=data, method=method)
    request.add_header("Accept", "application/json")
    if data is not None:
        request.add_header("Content-Type", "application/json")
    if token:
        request.add_header("Authorization", f"Bearer {token}")
    # Talk to the local backend directly, never through a proxy.
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(request, timeout=30) as response:
            text = response.read().decode()
            return json.loads(text) if text else {}
    except urllib.error.HTTPError as error:
        detail = error.read().decode(errors="replace")[:500]
        raise SystemExit(f"{method} {path} failed with HTTP {error.code}: {detail}") from None


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--api", default="http://localhost:8000/api/v1", help="OpsPilot API base URL")
    parser.add_argument("--schema", default="Acme Retail (mock)", help="Schema name as shown in Administration > Schemas")
    parser.add_argument("--email", required=True, help="Your OpsPilot admin email")
    parser.add_argument("--file", default=str(Path(__file__).with_name("business-terms.json")))
    args = parser.parse_args()

    password = getpass.getpass("OpsPilot password: ")
    token = call(args.api, "POST", "/auth/login", body={"email": args.email, "password": password})["access_token"]

    schemas = call(args.api, "GET", "/schemas?limit=100", token)["items"]
    matches = [s for s in schemas if s["name"].strip().lower() == args.schema.strip().lower()]
    if not matches:
        names = ", ".join(s["name"] for s in schemas) or "none"
        sys.exit(f"No schema named '{args.schema}'. Schemas found: {names}")
    schema_id = matches[0]["id"]

    existing = call(args.api, "GET", f"/business-terms?schema_source_id={schema_id}&limit=100", token)
    have = {t["name"].lower() for t in existing.get("items", [])}

    for term in json.loads(Path(args.file).read_text(encoding="utf-8")):
        if term["name"].lower() in have:
            print(f"  exists   {term['name']}")
            continue
        call(args.api, "POST", "/business-terms", token, {"schema_source_id": schema_id, **term})
        print(f"  created  {term['name']}")
    print("Done. See Administration > Business terms.")


if __name__ == "__main__":
    main()
