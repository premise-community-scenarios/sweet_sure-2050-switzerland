"""Package the generated SWEET-SURE views as a single offline HTML file."""

import argparse
import base64
import gzip
import json
from pathlib import Path
import re
from zipfile import ZIP_DEFLATED, ZipFile


RESULTS = Path(__file__).resolve().parents[2] / "results/stem_construction_metals"
PAGES = {
    "capacity": ("index.html", "Capacity additions"),
    "comparison": ("lifecycle_comparison.html", "Compare lifecycle scores"),
    "detail-sps1": ("lifecycle_scores.html", "Detailed pivot · SPS1"),
    "detail-sps2": ("lifecycle_scores_sps2.html", "Detailed pivot · SPS2"),
    "detail-sps3": ("lifecycle_scores_sps3.html", "Detailed pivot · SPS3"),
    "detail-sps4": ("lifecycle_scores_sps4.html", "Detailed pivot · SPS4"),
    "sensitivities": ("component_sensitivities.html", "Component sensitivities"),
}
DATA = re.compile(r'(<script id="(?:lifecycle|dashboard)-data" type="application/json">)(.*?)(</script>)', re.S)
BRIDGE = """<script>
const shareTarget = file => window.parent.postMessage({dashboardFile: file}, '*');
document.addEventListener('click', event => {
  const link = event.target.closest('a[href]');
  const file = link?.getAttribute('href');
  if (!file || !/^[a-z0-9_]+\\.(html|csv)$/.test(file)) return;
  event.preventDefault();
  shareTarget(file);
});
</script>"""


SHELL = """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>SWEET-SURE dashboard</title>
<style>
  body { margin: 0; background: #f2f7f6; color: #132527; font: 100%/1.5 system-ui, sans-serif; }
  iframe { display: block; width: 100%; height: 100vh; height: 100dvh; border: 0; }
  #status { padding: 1rem; }
  iframe[hidden], #status[hidden] { display: none; }
</style>
</head>
<body>
<p id="status" role="status">Opening dashboard…</p>
<iframe id="view" title="SWEET-SURE dashboard" hidden></iframe>
<script id="manifest" type="application/json">__MANIFEST__</script>
<script id="plotly-source" type="text/plain">__PLOTLY__</script>
__ASSETS__
<script>
const manifest = JSON.parse(document.getElementById('manifest').textContent);
const view = document.getElementById('view');
const status = document.getElementById('status');
const plotly = URL.createObjectURL(new Blob([document.getElementById('plotly-source').textContent], {
  type: 'text/javascript'
}));
let generation = 0;

function showStatus(text) {
  status.textContent = text;
  status.hidden = false;
  view.hidden = true;
}

function inflate(id) {
  const encoded = document.getElementById(id).textContent;
  const packed = Uint8Array.from(atob(encoded), c => c.charCodeAt(0));
  const stream = new Blob([packed]).stream().pipeThrough(new DecompressionStream('gzip'));
  return new Response(stream);
}

async function showPage() {
  const current = ++generation;
  const route = location.hash.slice(1);
  const page = Object.hasOwn(manifest.pages, route) ? manifest.pages[route] : manifest.pages.comparison;
  showStatus('Opening ' + page.title + '…');
  try {
    const html = await inflate(page.id).text();
    if (current !== generation) return;
    view.srcdoc = html.replace('__SHARED_PLOTLY_URL__', plotly);
    view.title = page.title;
    document.title = page.title + ' · SWEET-SURE';
    status.hidden = true;
    view.hidden = false;
  } catch (error) {
    if (current === generation) showStatus('Could not open this view. ' + error.message);
  }
}

async function download(file) {
  const data = await inflate(manifest.downloads[file]).arrayBuffer();
  const url = URL.createObjectURL(new Blob([data], {type:'text/csv;charset=utf-8'}));
  const link = document.createElement('a');
  link.href = url;
  link.download = file;
  link.click();
  setTimeout(() => URL.revokeObjectURL(url), 10_000);
}

window.addEventListener('message', event => {
  if (event.source !== view.contentWindow) return;
  const file = event.data?.dashboardFile;
  if (typeof file !== 'string') return;
  if (Object.hasOwn(manifest.routes, file)) {
    location.hash = manifest.routes[file];
  } else if (Object.hasOwn(manifest.downloads, file)) {
    download(file).catch(error => alert('Could not download ' + file + '. ' + error.message));
  }
});
window.addEventListener('hashchange', showPage);
showPage();
</script>
</body>
</html>
"""


def extract_page(path):
    html = path.read_text(encoding="utf-8")
    match = DATA.search(html)
    if match is None:
        raise ValueError(f"Missing dashboard data in {path.name}")
    data = json.loads(match[2])
    if "downloads" in data:
        data["downloads"] = {key: file for key, file in data["downloads"].items() if not file.startswith("../")}
        packed = json.dumps(data, ensure_ascii=False, separators=(",", ":")).replace("<", "\\u003c")
    else:
        packed = match[2]
    prefix, opening, remaining = html[match.end():].partition("<script>")
    plotly, closing, scripts = remaining.partition("</script>")
    if not opening or not closing or "plotly.js" not in plotly[:200]:
        raise ValueError(f"Missing the embedded Plotly distribution in {path.name}")
    if path.name.startswith("lifecycle_scores"):
        anchor = "  const link = element('a', title); link.href = data.downloads[file];"
        if scripts.count(anchor) != 1:
            raise ValueError(f"Unexpected full-export links in {path.name}")
        scripts = scripts.replace(anchor, "  if (!data.downloads[file]) continue;\n" + anchor)
    prefix_html = html[:match.start()].replace("</head>", BRIDGE + "\n</head>", 1)
    source = (prefix_html + match[1] + packed + match[3] + prefix +
              '<script src="__SHARED_PLOTLY_URL__"></script>' + scripts)
    return source, plotly


def append_asset(assets, identity, contents):
    packed = base64.b64encode(gzip.compress(contents, compresslevel=6, mtime=0)).decode("ascii")
    assets.append(f'<script id="{identity}" type="application/octet-stream">{packed}</script>')


def package(source, output):
    pages = dict(PAGES)
    has_crms = (source / "eu_crms.html").is_file()
    if has_crms:
        pages["eu-crms"] = ("eu_crms.html", "EU critical raw materials")
    downloads = {"annual_additions.csv", "lifecycle_annual_comparison.csv", "component_sensitivity_annual_scores.csv",
                 *(f"lifecycle_annual_sps{i}.csv" for i in range(1, 5))}
    if has_crms:
        downloads.update(("eu_crm_coverage.csv", "eu_crm_annual.csv", "eu_crm_before_after.csv"))
    manifest = {
        "routes": {filename: route for route, (filename, _) in pages.items()},
        "pages": {route: {"id": f"page-{route}", "title": title} for route, (_, title) in pages.items()},
        "downloads": {file: f"csv-{index}" for index, file in enumerate(sorted(downloads))},
    }
    assets = []
    library = None
    for route, (filename, _) in pages.items():
        if route == "eu-crms":
            html = (source / filename).read_text().replace("</head>", BRIDGE + "\n</head>", 1)
            append_asset(assets, f"page-{route}", html.encode())
            continue
        html, plotly = extract_page(source / filename)
        if has_crms:
            close = html.index("</nav>")
            html = (html[:close] + '<a href="eu_crms.html">EU critical raw materials</a>' + html[close:])
        if library is not None and library != plotly:
            raise ValueError(f"{filename} uses a different Plotly distribution")
        library = plotly
        append_asset(assets, f"page-{route}", html.encode())
    for filename, identity in manifest["downloads"].items():
        append_asset(assets, identity, (source / filename).read_bytes())
    if "</script" in library.lower():
        raise ValueError("Plotly contains a closing script tag")
    html = (SHELL.replace("__MANIFEST__", json.dumps(manifest))
            .replace("__PLOTLY__", library).replace("__ASSETS__", "\n".join(assets)))
    temporary = output.with_suffix(".tmp")
    temporary.write_text(html, encoding="utf-8")
    temporary.replace(output)
    archive = output.with_suffix(".zip")
    pending = archive.with_suffix(".zip.tmp")
    with ZipFile(pending, "w", ZIP_DEFLATED, compresslevel=6) as zipped:
        zipped.write(output, output.name)
    with ZipFile(pending) as zipped:
        if zipped.namelist() != [output.name] or zipped.testzip() is not None:
            raise ValueError("The dashboard ZIP failed its integrity check")
    pending.replace(archive)
    return archive


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, default=RESULTS / "additions_dashboard")
    parser.add_argument("--output", type=Path, default=RESULTS / "SWEET-SURE_dashboard_standalone.html")
    args = parser.parse_args()
    print(package(args.source, args.output))
