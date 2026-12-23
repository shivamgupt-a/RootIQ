"""Build a standalone replay from synthetic telemetry and the compiled dashboard."""

import argparse
import base64
import json
import math
import re
from html import escape
from pathlib import Path

from rootiq.api.schemas import Replay, Telemetry
from rootiq.replay import replay

ROOT = Path(__file__).resolve().parents[1]
OUTPUT = Path("artifacts/RootIQ-demo.html")
SITE_OUTPUT = Path("artifacts/public-demo/dist/index.html")


def example():
    """One sustained shift and one transient. Never read an evaluation or recording."""

    def signal(base, amplitude, start=0, stop=0, factor=1.0):
        values = []
        for t in range(721):
            noise = math.sin(t / 8) + 0.5 * math.sin(t / 3)
            level = base * (factor if start <= t < stop else 1)
            values.append(round(level * (1 + amplitude * noise), 6))
        return values

    data = Telemetry(
        incident_id="inc_" + "0" * 32,
        metrics={
            "checkoutservice_cpu": signal(1, 0.09, 240, 721, 12),
            "paymentservice_latency-90": signal(0.08, 0.02, 260, 721, 1.35),
            "cartservice_cpu": signal(0.7, 0.03, 500, 530, 8),
            "frontend_cpu": signal(2, 0.08),
            "shippingservice_mem": signal(120, 0.02),
            "currencyservice_cpu": signal(1.1, 0.05),
        },
    )
    result = replay(data.incident_id, data.frame())
    return Replay.model_validate(result).model_dump(exclude_unset=True)


def render(root):
    dashboard = root / "dashboard"
    assets = dashboard / "dist/assets"
    # Vite emits one entry and one stylesheet. Fail on code splitting or stale builds
    # rather than silently shipping a demo that needs files alongside it.
    (script,) = assets.glob("*.js")
    (stylesheet,) = assets.glob("*.css")
    (font,) = assets.glob("*.woff2")
    javascript = script.read_text(encoding="utf-8")
    css = stylesheet.read_text(encoding="utf-8")
    font_url = "/assets/" + font.name
    if "demo-data" not in javascript or font_url not in css:
        raise ValueError("Rebuild the dashboard before packaging the demo.")
    encoded = base64.b64encode(font.read_bytes()).decode("ascii")
    css = css.replace(font_url, "data:font/woff2;base64," + encoded)
    if re.search(r"</script", javascript, re.I) or "</style" in css.lower() or "/assets/" in css:
        raise ValueError("Dashboard assets cannot be inlined safely.")

    licenses = []
    for package in (
        "react",
        "react-dom",
        "scheduler",
        "lucide-react",
        "@fontsource-variable/inter",
    ):
        file = dashboard / "node_modules" / package / "LICENSE"
        licenses.append(package + "\n" + file.read_text(encoding="utf-8"))
    notices = escape("\n\n".join(licenses))
    payload = json.dumps(example(), allow_nan=False, separators=(",", ":")).replace("<", r"\u003c")
    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; font-src data:;
style-src 'unsafe-inline'; script-src 'unsafe-inline'; base-uri 'none'; form-action 'none'">
<title>RootIQ · Interactive incident replay</title>
<meta name="description" content="Investigate a synthetic microservice incident. Rewind the alert,
compare service rankings and inspect the metrics behind each diagnosis.">
<style>body{{margin:0}}{css}</style></head>
<body><div id="root"></div>
<noscript>Enable JavaScript to replay the synthetic incident.</noscript>
<script type="application/json" id="demo-data">{payload}</script>
<script type="module">{javascript}</script>
<details class="wrap"><summary>Third-party notices</summary>
<pre style="white-space:pre-wrap">{notices}</pre></details></body></html>"""


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--site", action="store_true", help="Write the static site's index.html")
    args = parser.parse_args()
    page = render(ROOT)
    output = ROOT / (SITE_OUTPUT if args.site else OUTPUT)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_bytes(page.encode("utf-8"))
    print(output)


if __name__ == "__main__":
    main()
