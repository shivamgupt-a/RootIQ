"""Exercise the locally served dashboard and analysis API without an RCAEval download."""

import argparse
import json
import re
import time
from urllib.error import URLError
from urllib.request import ProxyHandler, Request, build_opener


def check(port):
    base = f"http://127.0.0.1:{port}"
    client = build_opener(ProxyHandler({}))

    def read(path, payload=None):
        data = json.dumps(payload).encode() if payload is not None else None
        req = Request(base + path, data=data, headers={"Content-Type": "application/json"})
        with client.open(req, timeout=10) as response:
            return response.read()

    for attempt in range(30):
        try:
            health = json.loads(read("/health"))
            break
        except (URLError, TimeoutError):
            if attempt == 29:
                raise
            time.sleep(1)
    if health["status"] != "ok" or health["recordings"] != len(json.loads(read("/v1/recordings"))):
        raise RuntimeError("Catalog and health disagree.")

    html = read("/").decode()
    assets = re.findall(r'"/assets/([\w.-]+\.(?:css|js))"', html)
    if {name.rsplit(".", 1)[1] for name in assets} != {"css", "js"}:
        raise RuntimeError("The compiled dashboard is missing.")
    for name in assets:
        if not read("/assets/" + name):
            raise RuntimeError(f"Empty asset {name}.")

    payload = {"incident_id": "inc_" + "0" * 32, "metrics": {"cart_cpu": [1] * 240 + [5] * 180}}
    early = json.loads(read("/v1/replay", payload))["events"]
    if [(e["kind"], e["second"]) for e in early] != [("alert", 270)]:
        raise RuntimeError("Unexpected alert timing or a premature diagnosis.")
    payload["metrics"]["cart_cpu"].append(5)
    events = json.loads(read("/v1/replay", payload))["events"]
    direct = json.loads(read("/v1/diagnose", {**payload, "onset_s": 240}))
    if (
        len(events) != 2
        or events[:1] != early
        or events[1]["kind"] != "diagnosis"
        or events[1]["second"] != 420
        or events[1]["result"]["leaders"] != ["cart"]
        or events[1]["result"]["evidence"] != direct["evidence"]
    ):
        raise RuntimeError("Replay and diagnosis disagree on the synthetic CPU shift.")
    print(
        f"Dashboard OK. {health['recordings']} recordings. Alert 270s, diagnosis 420s, cart first."
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", default=8000, type=int)
    check(parser.parse_args().port)
