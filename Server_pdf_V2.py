import hashlib
import html
import io
from pathlib import Path
from urllib.parse import quote, unquote, urlparse
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer

try:
    import pymupdf as fitz
except ImportError:
    try:
        import fitz
    except ImportError:
        fitz = None

ROOT = Path(r"C:\panda_video")
CACHE_DIR = ROOT / ".panda_cache"
VIDEO_EXTS = {".mp4", ".webm", ".mkv", ".mov"}
IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".webp", ".gif"}


def pdf_key(pdf_path: Path) -> str:
    st = pdf_path.stat()
    raw = f"{pdf_path.resolve()}|{st.st_size}|{st.st_mtime_ns}".encode("utf-8")
    return hashlib.sha1(raw).hexdigest()[:16]


def render_pdf_page_png(pdf_path: Path, page_idx: int, dpi: int = 110) -> Path | None:
    if fitz is None:
        return None
    key = pdf_key(pdf_path)
    out_dir = CACHE_DIR / key
    out_dir.mkdir(parents=True, exist_ok=True)
    out = out_dir / f"p_{page_idx + 1}_d{dpi}.png"
    if out.exists():
        return out
    try:
        with fitz.open(pdf_path) as doc:
            if page_idx < 0 or page_idx >= len(doc):
                return None
            pix = doc[page_idx].get_pixmap(dpi=dpi)
            pix.save(str(out))
        return out
    except Exception:
        return None


def extract_single_page_pdf(pdf_path: Path, page_idx: int) -> bytes | None:
    if fitz is None:
        return None
    try:
        with fitz.open(pdf_path) as src:
            if page_idx < 0 or page_idx >= len(src):
                return None
            dst = fitz.open()
            dst.insert_pdf(src, from_page=page_idx, to_page=page_idx)
            buf = io.BytesIO()
            dst.save(buf)
            dst.close()
            return buf.getvalue()
    except Exception:
        return None


def safe_resolve_pdf(rel_name: str) -> Path | None:
    target = (ROOT / rel_name).resolve()
    if ROOT.resolve() not in target.parents and target != ROOT.resolve():
        return None
    if target.is_file() and target.suffix.lower() == ".pdf":
        return target
    return None


def build_hub_html() -> bytes:
    files = sorted([p for p in ROOT.iterdir() if p.is_file() and p.name != "panda_hub.py"])
    cards = []
    for p in files:
        ext = p.suffix.lower()
        name_esc = html.escape(p.name)
        url_q = quote(p.name)

        if ext in VIDEO_EXTS:
            badge = "VIDEO"
            media = f'<video controls preload="metadata" playsinline src="/{url_q}"></video>'
            actions = f'<a class="btn" href="/{url_q}" download>Download</a>'
        elif ext in IMAGE_EXTS:
            badge = "PHOTO"
            media = f'<a href="/{url_q}" target="_blank"><img src="/{url_q}" alt="{name_esc}" loading="lazy"></a>'
            actions = f'<a class="btn" href="/{url_q}" download>Download</a>'
        elif ext == ".pdf":
            badge = "PDF"
            thumb = render_pdf_page_png(p, 0, dpi=100)
            if thumb:
                t_url = f"/_pdf_page/{url_q}?page=1&dpi=100"
                media = f'<a href="/pdf-view/{url_q}"><img src="{t_url}" alt="{name_esc}" loading="lazy"></a>'
            else:
                media = f'<div class="file-box"><a href="/pdf-view/{url_q}">Open PDF Viewer</a></div>'
            actions = (
                f'<a class="btn" href="/pdf-view/{url_q}">All Pages Preview</a>'
                f'<a class="btn sec" href="/{url_q}" download>Full PDF</a>'
            )
        else:
            badge = "FILE"
            media = f'<div class="file-box"><a href="/{url_q}">Open {name_esc}</a></div>'
            actions = f'<a class="btn" href="/{url_q}" download>Download</a>'

        cards.append(f"""
        <div class="card">
          <div class="media">{media}</div>
          <div class="meta">
            <div class="row"><span class="badge">{badge}</span><div class="filename" title="{name_esc}">{name_esc}</div></div>
            <div class="actions">{actions}</div>
          </div>
        </div>
        """)

    page = f"""<!doctype html>
<html lang="hi">
<head>
  <meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
  <title>Panda Media Hub</title>
  <style>
    body {{ margin:0; padding:16px; background:#0d1017; color:#f3f4f6; font-family:system-ui,sans-serif; }}
    h1 {{ font-size:18px; margin:0 0 14px; }}
    .grid {{ display:grid; grid-template-columns:repeat(auto-fill,minmax(260px,1fr)); gap:14px; }}
    .card {{ background:#161b24; border:1px solid #283040; border-radius:12px; overflow:hidden; }}
    .media video, .media img {{ width:100%; aspect-ratio:16/9; object-fit:cover; display:block; background:#fff; }}
    .file-box {{ aspect-ratio:16/9; display:flex; align-items:center; justify-content:center; padding:12px; background:#11151d; }}
    .file-box a {{ color:#93c5fd; text-decoration:none; }}
    .meta {{ padding:10px 12px; display:flex; flex-direction:column; gap:8px; }}
    .row {{ display:flex; align-items:center; gap:8px; }}
    .badge {{ font-size:11px; font-weight:700; padding:3px 7px; border-radius:6px; background:#2563eb; color:#fff; }}
    .filename {{ font-size:13px; font-weight:600; overflow:hidden; text-overflow:ellipsis; white-space:nowrap; }}
    .actions {{ display:flex; gap:8px; flex-wrap:wrap; }}
    .btn {{ font-size:12px; padding:6px 10px; border-radius:8px; background:#1d4ed8; color:#fff; text-decoration:none; }}
    .btn.sec {{ background:#283040; }}
  </style>
</head>
<body>
  <h1>Panda Media Hub — C:\\panda_video</h1>
  <div class="grid">{''.join(cards) or '<p>कोई फ़ाइल नहीं मिली।</p>'}</div>
</body>
</html>"""
    return page.encode("utf-8")


def build_pdf_viewer_html(pdf_path: Path) -> bytes:
    total_pages = 0
    if fitz is not None:
        with fitz.open(pdf_path) as doc:
            total_pages = len(doc)
    name_esc = html.escape(pdf_path.name)
    url_q = quote(pdf_path.name)
    page_cards = []
    for i in range(1, total_pages + 1):
        img_url = f"/_pdf_page/{url_q}?page={i}&dpi=115"
        png_dl = f"/_pdf_page/{url_q}?page={i}&dpi=170&download=1"
        pdf_dl = f"/_pdf_page_pdf/{url_q}?page={i}"
        page_cards.append(f"""
        <div class="pcard" id="page-{i}" data-page="{i}">
          <div class="phead">Page {i} / {total_pages}</div>
          <div class="img-wrap">
            <img class="page-img" src="{img_url}" alt="Page {i}" loading="lazy">
          </div>
          <div class="pactions">
            <a class="btn" href="{pdf_dl}">Download Page {i} (PDF)</a>
            <a class="btn sec" href="{png_dl}">PNG</a>
          </div>
        </div>
        """)

    html_doc = f"""<!doctype html>
<html lang="hi">
<head>
  <meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
  <title>{name_esc} — Viewer</title>
  <style>
    body {{ margin:0; padding:12px; background:#0d1017; color:#f3f4f6; font-family:system-ui,sans-serif; }}
    .bar {{ position:sticky; top:0; z-index:20; display:flex; flex-wrap:wrap; gap:8px; align-items:center;
           background:#161b24; border:1px solid #283040; padding:10px 12px; border-radius:12px; margin-bottom:14px; }}
    .btn {{ font-size:12px; padding:7px 11px; border-radius:8px; background:#1d4ed8; color:#fff; text-decoration:none; border:0; cursor:pointer; }}
    .btn.sec {{ background:#283040; }}
    .title {{ font-size:13px; font-weight:700; margin-right:auto; }}
    .nav-group {{ display:flex; align-items:center; gap:6px; flex-wrap:wrap; }}
    .page-indicator {{ font-size:13px; font-weight:700; padding:5px 9px; border-radius:8px; background:#0f172a; border:1px solid #334155; }}
    .jump-input {{ width:68px; padding:6px 8px; border-radius:8px; border:1px solid #334155; background:#0b1019; color:#fff; font-size:13px; }}
    .pages {{ display:flex; flex-direction:column; gap:14px; align-items:center; overflow-x:auto; }}
    .pcard {{ width:100%; max-width:900px; background:#161b24; border:1px solid #283040; border-radius:12px; padding:10px; box-sizing:border-box; }}
    .phead {{ font-size:13px; color:#cbd5e1; margin-bottom:8px; }}
    .img-wrap {{ overflow-x:auto; }}
    .page-img {{ width:calc(var(--zoom, 1) * 100%); max-width:none; display:block; background:#fff; border-radius:6px; touch-action:manipulation; }}
    .pactions {{ display:flex; gap:8px; margin-top:10px; flex-wrap:wrap; }}
  </style>
</head>
<body>
  <div class="bar">
    <a class="btn sec" href="/">← Hub</a>
    <span class="title">{name_esc}</span>

    <div class="nav-group">
      <button class="btn sec" id="prevBtn" type="button" onclick="stepPage(-1)" title="Previous Page">←</button>
      <span class="page-indicator" id="pageIndicator">1 / {total_pages}</span>
      <button class="btn sec" id="nextBtn" type="button" onclick="stepPage(1)" title="Next Page">→</button>
      <input class="jump-input" id="jumpInput" type="number" min="1" max="{max(1, total_pages)}" value="1" aria-label="Page number">
      <button class="btn sec" type="button" onclick="jumpToInput()">Go</button>
    </div>

    <button class="btn sec" type="button" onclick="setZoom(-0.2)">Zoom -</button>
    <button class="btn sec" type="button" onclick="setZoom(0)">100%</button>
    <button class="btn sec" type="button" onclick="setZoom(0.2)">Zoom +</button>
    <a class="btn" href="/{url_q}" download>Download Full PDF</a>
  </div>
  <div class="pages" id="pagesBox">
    {''.join(page_cards) or '<p>पेज रेंडर नहीं हो सके (PyMuPDF जाँचें)।</p>'}
  </div>
  <script>
    const totalPages = {total_pages};
    let currentPage = 1;
    let zoom = 1;

    function applyZoom(val) {{
      zoom = Math.min(2.6, Math.max(0.6, +val.toFixed(2)));
      document.getElementById('pagesBox').style.setProperty('--zoom', zoom);
    }}

    function setZoom(delta) {{
      if (delta === 0) applyZoom(1);
      else applyZoom(zoom + delta);
    }}

    function updateIndicator(p) {{
      currentPage = Math.min(Math.max(1, p), Math.max(1, totalPages));
      document.getElementById('pageIndicator').textContent = `${{currentPage}} / ${{totalPages}}`;
      const input = document.getElementById('jumpInput');
      if (document.activeElement !== input) input.value = currentPage;
    }}

    function goToPage(p) {{
      if (!totalPages) return;
      const target = Math.min(Math.max(1, parseInt(p, 10) || 1), totalPages);
      updateIndicator(target);
      const el = document.getElementById(`page-${{target}}`);
      if (el) el.scrollIntoView({{ behavior: 'smooth', block: 'start' }});
    }}

    function jumpToInput() {{
      goToPage(document.getElementById('jumpInput').value);
    }}

    function stepPage(delta) {{
      goToPage(currentPage + delta);
    }}

    document.getElementById('jumpInput').addEventListener('keydown', (e) => {{
      if (e.key === 'Enter') jumpToInput();
    }});

    document.addEventListener('keydown', (e) => {{
      if (document.activeElement === document.getElementById('jumpInput')) return;
      if (e.key === 'ArrowLeft') stepPage(-1);
      if (e.key === 'ArrowRight') stepPage(1);
    }});

    document.querySelectorAll('.page-img').forEach((img) => {{
      let lastTap = 0;
      img.addEventListener('touchend', (e) => {{
        const now = Date.now();
        if (now - lastTap < 320) {{
          e.preventDefault();
          applyZoom(zoom > 1.05 ? 1 : 1.75);
          lastTap = 0;
        }} else {{
          lastTap = now;
        }}
      }}, {{ passive: false }});
      img.addEventListener('dblclick', () => {{
        applyZoom(zoom > 1.05 ? 1 : 1.75);
      }});
    }});

    const observer = new IntersectionObserver((entries) => {{
      const visible = entries
        .filter(en => en.isIntersecting)
        .sort((a, b) => b.intersectionRatio - a.intersectionRatio);
      if (visible.length) {{
        updateIndicator(parseInt(visible[0].target.dataset.page, 10));
      }}
    }}, {{ threshold: [0.25, 0.6] }});

    document.querySelectorAll('.pcard').forEach(card => observer.observe(card));
  </script>
</body>
</html>"""
    return html_doc.encode("utf-8")


class HubHandler(SimpleHTTPRequestHandler):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=str(ROOT), **kwargs)

    def do_GET(self):
        parsed = urlparse(self.path)
        path = unquote(parsed.path)
        qs = dict(pair.split("=", 1) for pair in parsed.query.split("&") if "=" in pair)

        if path in ("/", "/index.html"):
            data = build_hub_html()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
            return

        if path.startswith("/pdf-view/"):
            pdf_name = path[len("/pdf-view/"):]
            pdf_path = safe_resolve_pdf(pdf_name)
            if not pdf_path:
                self.send_error(404)
                return
            data = build_pdf_viewer_html(pdf_path)
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
            return

        if path.startswith("/_pdf_page/"):
            pdf_name = path[len("/_pdf_page/"):]
            pdf_path = safe_resolve_pdf(pdf_name)
            page_num = int(qs.get("page", "1"))
            dpi = int(qs.get("dpi", "115"))
            img_path = render_pdf_page_png(pdf_path, page_num - 1, dpi=dpi) if pdf_path else None
            if not img_path or not img_path.exists():
                self.send_error(404)
                return
            raw = img_path.read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", "image/png")
            if qs.get("download") == "1":
                self.send_header("Content-Disposition", f'attachment; filename="{pdf_path.stem}_page_{page_num}.png"')
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)
            return

        if path.startswith("/_pdf_page_pdf/"):
            pdf_name = path[len("/_pdf_page_pdf/"):]
            pdf_path = safe_resolve_pdf(pdf_name)
            page_num = int(qs.get("page", "1"))
            raw = extract_single_page_pdf(pdf_path, page_num - 1) if pdf_path else None
            if not raw:
                self.send_error(404)
                return
            self.send_response(200)
            self.send_header("Content-Type", "application/pdf")
            self.send_header("Content-Disposition", f'attachment; filename="{pdf_path.stem}_page_{page_num}.pdf"')
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)
            return

        try:
            return super().do_GET()
        except ConnectionResetError:
            pass


if __name__ == "__main__":
    ThreadingHTTPServer(("0.0.0.0", 8000), HubHandler).serve_forever()
