import hashlib
import html
import io
import json
import re
import shutil
import subprocess
import threading
import time
from pathlib import Path
from urllib.parse import parse_qs, quote, unquote, urlparse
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
START_TIME = time.time()
VIDEO_EXTS = {".mp4", ".webm", ".mkv", ".mov"}
IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".webp", ".gif"}
FFMPEG = shutil.which("ffmpeg")

CHUNK_SIZE = 256 * 1024
CACHE_MAX_MB = 250
MAX_CONCURRENT_STREAMS = 6

CACHE_LOCK = threading.Lock()
STATS_LOCK = threading.Lock()
STREAM_SEM = threading.Semaphore(MAX_CONCURRENT_STREAMS)
ACTIVE_STREAMS = 0

FAVICON_SVG = (
    b'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="#38bdf8">'
    b'<circle cx="12" cy="12" r="10"/></svg>'
)

ICONS = {
    "hub": '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M3 10.5 12 3l9 7.5V20a1 1 0 0 1-1 1h-5v-6H9v6H4a1 1 0 0 1-1-1v-9.5Z"/></svg>',
    "prev": '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.6"><path d="m15 18-6-6 6-6"/></svg>',
    "next": '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.6"><path d="m9 6 6 6-6 6"/></svg>',
    "zoom_in": '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><circle cx="11" cy="11" r="7"/><path d="m21 21-4.35-4.35M11 8v6M8 11h6"/></svg>',
    "zoom_out": '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><circle cx="11" cy="11" r="7"/><path d="m21 21-4.35-4.35M8 11h6"/></svg>',
    "reset": '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M3 12a9 9 0 1 0 3-6.7L3 8"/><path d="M3 3v5h5"/></svg>',
    "dl": '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M12 3v12m0 0-4-4m4 4 4-4M4 20h16"/></svg>',
    "pdf": '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z"/><path d="M14 2v6h6M8 13h8M8 17h5"/></svg>',
    "play": '<svg viewBox="0 0 24 24" fill="currentColor"><path d="M8 5.5v13l11-6.5-11-6.5Z"/></svg>',
    "pip": '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><rect x="2" y="4" width="20" height="16" rx="2"/><rect x="11" y="11" width="9" height="7" rx="1"/></svg>',
    "fs": '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M8 3H5a2 2 0 0 0-2 2v3m18 0V5a2 2 0 0 0-2-2h-3M3 16v3a2 2 0 0 0 2 2h3m13-5v3a2 2 0 0 1-2 2h-3"/></svg>',
    "more": '<svg viewBox="0 0 24 24" fill="currentColor"><circle cx="5" cy="12" r="2"/><circle cx="12" cy="12" r="2"/><circle cx="19" cy="12" r="2"/></svg>',
    "vol_on": '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M11 5 6 9H2v6h4l5 4V5Z"/><path d="M15.5 8.5a5 5 0 0 1 0 7M19 5a10 10 0 0 1 0 14"/></svg>',
    "vol_off": '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M11 5 6 9H2v6h4l5 4V5Z"/><path d="m23 9-6 6M17 9l6 6"/></svg>',
    "eye": '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M2 12s3.6-7 10-7 10 7 10 7-3.6 7-10 7-10-7-10-7Z"/><circle cx="12" cy="12" r="3"/></svg>',
    "fit": '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M8 3H5a2 2 0 0 0-2 2v3m18 0V5a2 2 0 0 0-2-2h-3M3 16v3a2 2 0 0 0 2 2h3m13-5v3a2 2 0 0 1-2 2h-3"/></svg>',
    "link": '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M10 13a5 5 0 0 0 7.54.54l3-3a5 5 0 0 0-7.07-7.07l-1.72 1.71"/><path d="M14 11a5 5 0 0 0-7.54-.54l-3 3a5 5 0 0 0 7.07 7.07l1.71-1.71"/></svg>',
    "info": '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><circle cx="12" cy="12" r="10"/><path d="M12 16v-4m0-4h.01"/></svg>',
}


def file_key(path: Path) -> str:
    st = path.stat()
    raw = f"{path.resolve()}|{st.st_size}|{st.st_mtime_ns}".encode("utf-8")
    return hashlib.sha1(raw).hexdigest()[:16]


def format_size(num_bytes: int) -> str:
    if num_bytes < 1024 ** 2:
        return f"{num_bytes / 1024:.1f} KB"
    if num_bytes < 1024 ** 3:
        return f"{num_bytes / (1024 ** 2):.1f} MB"
    return f"{num_bytes / (1024 ** 3):.2f} GB"


def get_cache_size_mb() -> float:
    if not CACHE_DIR.exists():
        return 0.0
    total = 0
    for f in CACHE_DIR.rglob("*"):
        if f.is_file():
            try:
                total += f.stat().st_size
            except OSError:
                pass
    return round(total / (1024 ** 2), 2)


def prune_cache_if_needed() -> None:
    if not CACHE_DIR.exists():
        return
    max_bytes = CACHE_MAX_MB * 1024 * 1024
    files = []
    total = 0
    for f in CACHE_DIR.rglob("*"):
        if f.is_file():
            try:
                st = f.stat()
                total += st.st_size
                files.append((st.st_mtime, st.st_size, f))
            except OSError:
                pass
    if total <= max_bytes:
        return
    files.sort(key=lambda item: item[0])
    target_bytes = int(max_bytes * 0.8)
    for _, sz, path in files:
        if total <= target_bytes:
            break
        try:
            path.unlink()
            total -= sz
        except OSError:
            pass


def render_video_poster_jpg(video_path: Path) -> Path | None:
    if not FFMPEG:
        return None
    out_dir = CACHE_DIR / "video_posters"
    out = out_dir / f"{file_key(video_path)}.jpg"
    if out.exists():
        return out
    with CACHE_LOCK:
        if out.exists():
            return out
        out_dir.mkdir(parents=True, exist_ok=True)
        try:
            cmd = [
                FFMPEG,
                "-y",
                "-ss",
                "00:00:01",
                "-i",
                str(video_path),
                "-frames:v",
                "1",
                "-vf",
                "scale=640:-2",
                "-q:v",
                "4",
                str(out),
            ]
            subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=8, check=False)
            prune_cache_if_needed()
            return out if out.exists() else None
        except Exception:
            return None


def render_pdf_page_png(pdf_path: Path, page_idx: int, dpi: int = 130) -> Path | None:
    if fitz is None:
        return None
    key = file_key(pdf_path)
    out_dir = CACHE_DIR / key
    out = out_dir / f"p_{page_idx + 1}_d{dpi}.png"
    if out.exists():
        return out
    with CACHE_LOCK:
        if out.exists():
            return out
        out_dir.mkdir(parents=True, exist_ok=True)
        try:
            with fitz.open(pdf_path) as doc:
                if page_idx < 0 or page_idx >= len(doc):
                    return None
                pix = doc[page_idx].get_pixmap(dpi=dpi)
                pix.save(str(out))
            prune_cache_if_needed()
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


def safe_resolve_file(rel_name: str, allowed_exts: set[str] | None = None) -> Path | None:
    target = (ROOT / rel_name).resolve()
    if ROOT.resolve() not in target.parents and target != ROOT.resolve():
        return None
    if not target.is_file():
        return None
    if allowed_exts and target.suffix.lower() not in allowed_exts:
        return None
    return target


def build_hub_html() -> bytes:
    files = sorted([p for p in ROOT.iterdir() if p.is_file() and p.name != "panda_hub.py"])
    cards = []
    for p in files:
        ext = p.suffix.lower()
        name_esc = html.escape(p.name)
        url_q = quote(p.name)
        size_str = format_size(p.stat().st_size)

        if ext in VIDEO_EXTS:
            badge = "VIDEO"
            poster = render_video_poster_jpg(p)
            poster_attr = f' poster="/_video_poster/{url_q}"' if poster else ""
            thumb_html = (
                f'<img src="/_video_poster/{url_q}" alt="{name_esc}" loading="lazy">'
                if poster
                else f'<video preload="metadata" playsinline{poster_attr} src="/{url_q}#t=0.5"></video>'
            )
            media = (
                f'<button class="poster-btn" type="button" onclick="openVideoModal(\'/{url_q}\', \'{name_esc}\')" aria-label="Play {name_esc}">'
                f'{thumb_html}'
                f'<span class="play-fab">{ICONS["play"]}</span>'
                f'<span class="size-pill">{size_str}</span>'
                f'</button>'
            )
            actions = (
                f'<button class="btn" type="button" onclick="openVideoModal(\'/{url_q}\', \'{name_esc}\')">{ICONS["play"]} Watch</button>'
                f'<a class="btn ghost" href="/{url_q}" download>{ICONS["dl"]} Save</a>'
            )
        elif ext in IMAGE_EXTS:
            badge = "PHOTO"
            media = f'<a href="/{url_q}" target="_blank"><img src="/{url_q}" alt="{name_esc}" loading="lazy"></a>'
            actions = f'<a class="btn" href="/{url_q}" download>{ICONS["dl"]} Download</a>'
        elif ext == ".pdf":
            badge = "PDF"
            thumb = render_pdf_page_png(p, 0, dpi=100)
            if thumb:
                t_url = f"/_pdf_page/{url_q}?page=1&dpi=100"
                media = f'<a href="/pdf-view/{url_q}"><img src="{t_url}" alt="{name_esc}" loading="lazy"></a>'
            else:
                media = f'<div class="file-box"><a href="/pdf-view/{url_q}">{ICONS["pdf"]} Open Viewer</a></div>'
            actions = (
                f'<a class="btn" href="/pdf-view/{url_q}">{ICONS["pdf"]} Reader</a>'
                f'<a class="btn ghost" href="/{url_q}" download>{ICONS["dl"]} Full PDF</a>'
            )
        else:
            badge = "FILE"
            media = f'<div class="file-box"><a href="/{url_q}">{name_esc}</a></div>'
            actions = f'<a class="btn ghost" href="/{url_q}" download>{ICONS["dl"]} Download</a>'

        cards.append(f"""
        <article class="card">
          <div class="media">{media}</div>
          <div class="meta">
            <div class="row"><span class="badge">{badge}</span><div class="filename" title="{name_esc}">{name_esc}</div></div>
            <div class="actions">{actions}</div>
          </div>
        </article>
        """)

    page = f"""<!doctype html>
<html lang="hi">
<head>
  <meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
  <title>Panda Media Hub</title>
  <style>
    :root {{ --bg:#070a10; --panel:rgba(17,24,39,.88); --line:rgba(148,163,184,.18); --accent:#38bdf8; --accent2:#f59e0b; --text:#f8fafc; --muted:#94a3b8; }}
    * {{ box-sizing:border-box; }}
    body {{ margin:0; padding:16px; background:radial-gradient(circle at 15% 0%, #132238 0%, var(--bg) 55%); color:var(--text); font-family:system-ui,-apple-system,sans-serif; }}
    .hdr {{ display:flex; align-items:center; justify-content:space-between; gap:12px; padding:14px 16px; border:1px solid var(--line); border-radius:16px; background:var(--panel); backdrop-filter:blur(12px); margin-bottom:16px; }}
    .brand {{ display:flex; align-items:center; gap:10px; font-weight:800; letter-spacing:.3px; }}
    .panda-dot {{ width:12px; height:12px; border-radius:50%; background:linear-gradient(135deg,var(--accent),var(--accent2)); box-shadow:0 0 14px var(--accent); }}
    .subpath {{ color:var(--muted); font-size:12px; }}
    .grid {{ display:grid; grid-template-columns:repeat(auto-fill,minmax(275px,1fr)); gap:14px; }}
    .card {{ background:var(--panel); border:1px solid var(--line); border-radius:16px; overflow:hidden; box-shadow:0 12px 30px rgba(0,0,0,.35); }}
    .media {{ position:relative; aspect-ratio:16/9; background:#0b111c; overflow:hidden; }}
    .media img, .media video {{ width:100%; height:100%; object-fit:cover; display:block; }}
    .poster-btn {{ position:relative; width:100%; height:100%; padding:0; border:0; background:#05080f; cursor:pointer; display:block; }}
    .play-fab {{ position:absolute; left:50%; top:50%; transform:translate(-50%,-50%); width:54px; height:54px; border-radius:999px;
                 display:flex; align-items:center; justify-content:center; background:rgba(2,6,23,.78); border:1px solid rgba(255,255,255,.28);
                 color:#fff; backdrop-filter:blur(8px); box-shadow:0 10px 26px rgba(0,0,0,.5); }}
    .play-fab svg {{ width:22px; height:22px; margin-left:2px; }}
    .size-pill {{ position:absolute; right:10px; bottom:10px; padding:4px 8px; border-radius:999px; background:rgba(2,6,23,.82);
                 border:1px solid rgba(148,163,184,.25); color:#e2e8f0; font-size:11px; font-weight:700; }}
    .file-box {{ width:100%; height:100%; display:flex; align-items:center; justify-content:center; gap:8px; padding:14px; background:#0b111c; }}
    .file-box a {{ color:#7dd3fc; text-decoration:none; display:inline-flex; align-items:center; gap:6px; }}
    .meta {{ padding:12px; display:flex; flex-direction:column; gap:10px; }}
    .row {{ display:flex; align-items:center; gap:8px; }}
    .badge {{ font-size:10px; font-weight:800; letter-spacing:.6px; padding:4px 8px; border-radius:999px; background:rgba(56,189,248,.16); color:#7dd3fc; border:1px solid rgba(56,189,248,.35); }}
    .filename {{ font-size:13px; font-weight:700; overflow:hidden; text-overflow:ellipsis; white-space:nowrap; }}
    .actions {{ display:flex; gap:8px; flex-wrap:wrap; }}
    .btn {{ display:inline-flex; align-items:center; gap:6px; font-size:12px; font-weight:700; padding:7px 12px; border-radius:10px; background:linear-gradient(135deg,#0284c7,#2563eb); color:#fff; text-decoration:none; border:1px solid rgba(255,255,255,.12); cursor:pointer; }}
    .btn.ghost {{ background:rgba(30,41,59,.85); color:#e2e8f0; }}
    svg {{ width:15px; height:15px; flex-shrink:0; }}

    .vmodal {{ position:fixed; inset:0; z-index:60; display:none; align-items:center; justify-content:center; padding:12px;
             background:rgba(2,6,23,.88); backdrop-filter:blur(10px); }}
    .vmodal.open {{ display:flex; }}
    .vsheet {{ width:min(940px, 100%); border-radius:20px; border:1px solid var(--line); background:#0b1220; overflow:hidden; box-shadow:0 24px 60px rgba(0,0,0,.75); }}
    .vhead {{ display:flex; align-items:center; justify-content:space-between; gap:10px; padding:12px 14px; border-bottom:1px solid var(--line); }}
    .vtitle {{ font-size:13px; font-weight:800; overflow:hidden; text-overflow:ellipsis; white-space:nowrap; }}
    .vbody {{ position:relative; background:#000; }}
    .vbody video {{ width:100%; max-height:70vh; display:block; background:#000; }}
    .vfoot {{ display:flex; align-items:center; justify-content:space-between; gap:10px; padding:10px 14px; font-size:12px; color:var(--muted); flex-wrap:wrap; }}
    .foot-group {{ display:inline-flex; align-items:center; gap:8px; flex-wrap:wrap; }}
    .resume-tag {{ color:#7dd3fc; font-weight:700; }}
    .speed-wrap {{ display:inline-flex; align-items:center; gap:6px; }}
    .speed-select {{ padding:6px 10px; border-radius:10px; border:1px solid var(--line); background:#0f172a; color:#f8fafc; font-size:12px; font-weight:700; outline:none; }}
  </style>
</head>
<body>
  <header class="hdr">
    <div class="brand"><span class="panda-dot"></span><span>PANDA HUB</span></div>
    <div class="subpath">C:\\panda_video</div>
  </header>
  <main class="grid">{''.join(cards) or '<p>कोई फ़ाइल नहीं मिली।</p>'}</main>

  <div class="vmodal" id="vmodal" onclick="if(event.target===this)closeVideoModal()">
    <div class="vsheet">
      <div class="vhead">
        <span class="vtitle" id="vtitle">Video</span>
        <button class="btn ghost" type="button" onclick="closeVideoModal()">Close</button>
      </div>
      <div class="vbody">
        <video id="vplayer" controls playsinline preload="metadata"></video>
      </div>
      <div class="vfoot">
        <div class="foot-group">
          <span class="resume-tag" id="resumeLabel">Start</span>
          <button class="btn ghost" type="button" onclick="restartVideo()">Restart</button>
        </div>
        <div class="foot-group">
          <label class="speed-wrap" for="speedSelect">
            <span>Speed</span>
            <select class="speed-select" id="speedSelect" onchange="setSpeed(this.value)">
              <option value="0.25">0.25x</option>
              <option value="0.5">0.5x</option>
              <option value="0.75">0.75x</option>
              <option value="1" selected>1x</option>
              <option value="1.25">1.25x</option>
              <option value="1.5">1.5x</option>
              <option value="1.75">1.75x</option>
              <option value="2">2x</option>
            </select>
          </label>
          <button class="btn ghost" type="button" onclick="togglePip()" title="Picture-in-Picture">{ICONS["pip"]} PiP</button>
          <button class="btn ghost" type="button" onclick="toggleFullscreen()" title="Fullscreen">{ICONS["fs"]} Full</button>
          <a class="btn ghost" id="vdl" href="#" download>{ICONS["dl"]} Save</a>
        </div>
      </div>
    </div>
  </div>

  <script>
    const vmodal = document.getElementById("vmodal");
    const vplayer = document.getElementById("vplayer");
    const speedSelect = document.getElementById("speedSelect");
    const resumeLabel = document.getElementById("resumeLabel");
    let currentSrc = "";
    let pendingResume = 0;

    function progressKey(src) {{
      return "panda_vid_pos:" + src;
    }}

    function fmtTime(sec) {{
      const s = Math.max(0, Math.floor(sec || 0));
      const m = Math.floor(s / 60);
      const r = s % 60;
      return `${{m}}:${{String(r).padStart(2, "0")}}`;
    }}

    function saveProgress() {{
      if (!currentSrc || !isFinite(vplayer.currentTime)) return;
      const dur = vplayer.duration || 0;
      if (dur > 0 && vplayer.currentTime / dur > 0.95) {{
        localStorage.removeItem(progressKey(currentSrc));
        return;
      }}
      if (vplayer.currentTime > 1.5) {{
        localStorage.setItem(progressKey(currentSrc), String(Math.floor(vplayer.currentTime)));
      }}
    }}

    function setSpeed(val) {{
      const rate = parseFloat(val) || 1;
      vplayer.playbackRate = rate;
    }}

    function restartVideo() {{
      pendingResume = 0;
      if (currentSrc) localStorage.removeItem(progressKey(currentSrc));
      vplayer.currentTime = 0;
      resumeLabel.textContent = "Restarted (0:00)";
      vplayer.play().catch(() => {{}});
    }}

    async function togglePip() {{
      try {{
        if (document.pictureInPictureElement) {{
          await document.exitPictureInPicture();
        }} else if (vplayer.requestPictureInPicture) {{
          await vplayer.requestPictureInPicture();
        }}
      }} catch (_) {{}}
    }}

    function toggleFullscreen() {{
      try {{
        if (document.fullscreenElement) {{
          document.exitFullscreen();
        }} else if (vplayer.requestFullscreen) {{
          vplayer.requestFullscreen();
        }} else if (vplayer.webkitEnterFullscreen) {{
          vplayer.webkitEnterFullscreen();
        }}
      }} catch (_) {{}}
    }}

    function openVideoModal(src, title) {{
      currentSrc = src;
      document.getElementById("vtitle").textContent = title;
      document.getElementById("vdl").href = src;
      const saved = parseFloat(localStorage.getItem(progressKey(src)) || "0") || 0;
      pendingResume = saved;
      resumeLabel.textContent = saved > 1.5 ? `Resume at ${{fmtTime(saved)}}` : "Start";

      vplayer.src = src;
      speedSelect.value = "1";
      vplayer.playbackRate = 1;
      vmodal.classList.add("open");
      vplayer.play().catch(() => {{}});
    }}

    vplayer.addEventListener("loadedmetadata", () => {{
      if (pendingResume > 1.5 && vplayer.duration && pendingResume < vplayer.duration * 0.95) {{
        vplayer.currentTime = pendingResume;
      }}
      pendingResume = 0;
    }});

    vplayer.addEventListener("timeupdate", saveProgress);
    vplayer.addEventListener("pause", saveProgress);

    function closeVideoModal() {{
      saveProgress();
      vplayer.pause();
      vplayer.removeAttribute("src");
      vplayer.load();
      currentSrc = "";
      vmodal.classList.remove("open");
    }}

    document.addEventListener("keydown", (e) => {{ if (e.key === "Escape") closeVideoModal(); }});
  </script>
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

    html_doc = rf"""<!doctype html>
<html lang="hi">
<head>
  <meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
  <title>{name_esc} — Ghost Edge Reader</title>
  <style>
    :root {{ --bg:#05080f; --glass:rgba(10,16,30,.72); --line:rgba(148,163,184,.18); --accent:#38bdf8; --accent2:#f59e0b; --text:#f8fafc; --muted:#94a3b8; --tint:none; }}
    * {{ box-sizing:border-box; }}
    body {{ margin:0; padding:10px 10px 84px; background:radial-gradient(circle at 50% -15%, #162844 0%, var(--bg) 62%); color:var(--text); font-family:system-ui,-apple-system,sans-serif; }}

    .top-ghost {{ position:sticky; top:10px; z-index:30; display:flex; align-items:center; justify-content:space-between; gap:8px;
                 padding:8px 10px; border-radius:999px; background:var(--glass); border:1px solid var(--line);
                 backdrop-filter:blur(16px); box-shadow:0 12px 30px rgba(0,0,0,.45); margin-bottom:10px; }}
    .chip {{ display:inline-flex; align-items:center; gap:6px; height:34px; padding:0 12px; border-radius:999px;
            border:1px solid var(--line); background:rgba(30,41,59,.78); color:var(--text); font-size:12px; font-weight:800; text-decoration:none; cursor:pointer; }}
    .status-dot {{ font-size:11px; color:var(--muted); padding-right:4px; }}

    .stage-wrap {{ position:relative; border-radius:22px; overflow:hidden; border:1px solid var(--line); background:#090e19; height:74vh; box-shadow:0 18px 46px rgba(0,0,0,.5); }}
    .stage-counter {{ position:absolute; top:12px; right:12px; z-index:25; padding:6px 12px; border-radius:999px;
                      background:rgba(2,6,23,.82); border:1px solid rgba(148,163,184,.28); color:#f8fafc;
                      font-size:12px; font-weight:800; backdrop-filter:blur(10px); pointer-events:none; }}
    .viewport {{ position:relative; overflow:hidden; width:100%; height:100%; padding:10px; display:flex; justify-content:center; align-items:center; touch-action:none; }}
    .viewport.fit-width {{ overflow:auto; align-items:flex-start; }}
    .shimmer {{ position:absolute; inset:10px; border-radius:14px; background:linear-gradient(90deg, rgba(30,41,59,.35) 25%, rgba(56,189,248,.14) 50%, rgba(30,41,59,.35) 75%);
                background-size:220% 100%; animation:sweep 1.2s infinite linear; pointer-events:none; opacity:0; transition:opacity .2s; }}
    .viewport.loading .shimmer {{ opacity:1; }}
    @keyframes sweep {{ 0% {{ background-position:100% 0; }} 100% {{ background-position:-100% 0; }} }}
    .page-img {{ max-width:100%; max-height:100%; width:auto; height:auto; object-fit:contain; background:#fff; border-radius:10px;
                 box-shadow:0 12px 30px rgba(0,0,0,.5); transform-origin:center center; will-change:transform; user-select:none; -webkit-user-drag:none; filter:var(--tint); }}
    .viewport.fit-width .page-img {{ max-width:none; max-height:none; width:100%; }}
    .viewport.loading .page-img {{ opacity:.35; }}

    .edge-zone {{ position:absolute; top:0; bottom:0; width:44px; z-index:20; display:flex; align-items:center; justify-content:center;
                 border:0; background:transparent; color:#fff; mix-blend-mode:difference;
                 cursor:pointer; -webkit-tap-highlight-color:transparent; outline:none; transition:opacity .18s, transform .14s; }}
    .edge-zone.right {{ right:0; }}
    .edge-zone.left {{ left:0; }}
    .edge-zone:hover, .edge-zone:active, .edge-zone:focus {{ background:transparent; box-shadow:none; transform:scale(1.08); }}
    .edge-zone:disabled {{ opacity:.18; cursor:not-allowed; }}
    .stage-wrap.zoomed .edge-zone {{ opacity:0; pointer-events:none; }}

    .bottom-pill {{ position:fixed; left:50%; bottom:14px; transform:translateX(-50%); z-index:35;
                  display:flex; align-items:center; gap:10px; padding:9px 16px; border-radius:999px;
                  background:var(--glass); border:1px solid rgba(255,255,255,.16); backdrop-filter:blur(20px);
                  box-shadow:0 16px 40px rgba(0,0,0,.6); color:#f8fafc; font-size:12px; font-weight:800; cursor:pointer; }}

    .backdrop {{ position:fixed; inset:0; z-index:45; background:rgba(2,6,23,.62); backdrop-filter:blur(4px); display:none; }}
    .backdrop.open {{ display:block; }}
    .sheet {{ position:fixed; left:50%; bottom:0; transform:translate(-50%, 100%); z-index:50; width:min(640px, 100%);
             background:#0c1424; border:1px solid var(--line); border-radius:24px 24px 0 0; padding:16px 16px 24px;
             box-shadow:0 -18px 50px rgba(0,0,0,.7); transition:transform .24s ease; max-height:84vh; overflow-y:auto; }}
    .sheet.open {{ transform:translate(-50%, 0); }}
    .sheet-head {{ display:flex; align-items:center; justify-content:space-between; gap:10px; margin-bottom:12px; }}
    .sheet-title {{ font-size:13px; font-weight:800; overflow:hidden; text-overflow:ellipsis; white-space:nowrap; }}
    .sheet-grid {{ display:flex; flex-wrap:wrap; gap:8px; margin-bottom:12px; }}
    .menu-list {{ display:flex; flex-direction:column; gap:6px; margin-bottom:12px; }}
    .menu-item {{ width:100%; display:flex; align-items:center; justify-content:space-between; gap:10px; padding:11px 12px;
                  border-radius:14px; border:1px solid var(--line); background:rgba(15,23,42,.85); color:var(--text);
                  font-size:12px; font-weight:700; cursor:pointer; text-align:left; }}
    .menu-left {{ display:flex; align-items:center; gap:9px; }}
    .menu-val {{ color:#7dd3fc; font-size:11px; font-weight:800; }}
    .info-box {{ font-size:11px; color:var(--muted); padding:9px 12px; border-radius:12px; background:#060c17; border:1px solid var(--line); margin-bottom:12px; }}
    .btn {{ display:inline-flex; align-items:center; justify-content:center; gap:6px; min-height:38px; padding:0 12px; border-radius:12px;
            border:1px solid var(--line); background:rgba(30,41,59,.9); color:var(--text); font-size:12px; font-weight:700; text-decoration:none; cursor:pointer; }}
    .btn.primary {{ background:linear-gradient(135deg,#0284c7,#2563eb); border-color:rgba(255,255,255,.15); }}
    .jump {{ width:82px; height:38px; border-radius:12px; border:1px solid rgba(245,158,11,.45); background:#020617; color:#fef3c7; font-size:13px; font-weight:800; text-align:center; outline:none; }}
    svg {{ width:20px; height:20px; flex-shrink:0; }}
    .top-ghost svg, .bottom-pill svg, .sheet svg {{ width:16px; height:16px; }}
  </style>
</head>
<body>
  <header class="top-ghost">
    <a class="chip" href="/">{ICONS["hub"]} Hub</a>
    <span class="status-dot" id="statusText">Loading</span>
    <button class="chip" type="button" onclick="toggleSheet(true)" aria-label="More options">{ICONS["more"]}</button>
  </header>

  <section class="stage-wrap" id="stageWrap">
    <span class="stage-counter" id="counter">1 / {max(1, total_pages)}</span>
    <button class="edge-zone left" id="prevBtn" type="button" onclick="step(-1)" title="Previous Page">{ICONS["prev"]}</button>
    <div class="viewport loading" id="viewport">
      <div class="shimmer"></div>
      <img class="page-img" id="pageImg" src="/_pdf_page/{url_q}?page=1&dpi=130" alt="Page 1">
    </div>
    <button class="edge-zone right" id="nextBtn" type="button" onclick="step(1)" title="Next Page">{ICONS["next"]}</button>
  </section>

  <button class="bottom-pill" type="button" onclick="toggleSheet(true)">
    {ICONS["dl"]} <span id="pillText">Save Page 1</span>
  </button>

  <div class="backdrop" id="backdrop" onclick="toggleSheet(false)"></div>
  <aside class="sheet" id="sheet" aria-label="Reader Tools">
    <div class="sheet-head">
      <span class="sheet-title">{name_esc}</span>
      <button class="btn" type="button" onclick="toggleSheet(false)">Close</button>
    </div>

    <div class="menu-list">
      <button class="menu-item" type="button" onclick="toggleMute()">
        <span class="menu-left"><span id="volIcon">{ICONS["vol_on"]}</span><span>Sound / Radhe Dhun</span></span>
        <span class="menu-val" id="volLabel">On</span>
      </button>
      <button class="menu-item" type="button" onclick="cycleTint()">
        <span class="menu-left">{ICONS["eye"]}<span>Comfort Tint</span></span>
        <span class="menu-val" id="tintLabel">Standard</span>
      </button>
      <button class="menu-item" type="button" onclick="toggleFitMode()">
        <span class="menu-left">{ICONS["fit"]}<span>Page Fit Mode</span></span>
        <span class="menu-val" id="fitLabel">Fit Page</span>
      </button>
      <button class="menu-item" type="button" onclick="copyPageLink()">
        <span class="menu-left">{ICONS["link"]}<span>Copy Page Bookmark Link</span></span>
        <span class="menu-val" id="linkLabel">Copy</span>
      </button>
      <button class="menu-item" type="button" onclick="toggleInfo()">
        <span class="menu-left">{ICONS["info"]}<span>Page & Server Info</span></span>
        <span class="menu-val" id="infoLabel">Check</span>
      </button>
    </div>
    <div class="info-box" id="infoBox" style="display:none;">Loading...</div>

    <div class="sheet-grid">
      <input class="jump" id="jumpInput" type="number" min="1" max="{max(1, total_pages)}" value="1" placeholder="Page #" aria-label="Jump to page">
      <button class="btn" type="button" onclick="adjZoom(-0.25)" title="Zoom Out">{ICONS["zoom_out"]}</button>
      <button class="btn" type="button" id="zoomLabel" onclick="setZoom(1, 0, 0)" title="Reset Zoom">{ICONS["reset"]} <span id="zoomText">100%</span></button>
      <button class="btn" type="button" onclick="adjZoom(0.25)" title="Zoom In">{ICONS["zoom_in"]}</button>
    </div>
    <div class="sheet-grid">
      <a class="btn primary" id="dlPdfBtn" href="/_pdf_page_pdf/{url_q}?page=1">{ICONS["dl"]} <span id="dlPdfText">Page 1 (PDF)</span></a>
      <a class="btn" id="dlPngBtn" href="/_pdf_page/{url_q}?page=1&dpi=160&download=1">{ICONS["dl"]} <span id="dlPngText">Page 1 (PNG)</span></a>
      <a class="btn" href="/{url_q}" download>{ICONS["dl"]} Full PDF</a>
    </div>
  </aside>

  <script>
    const totalPages = {total_pages};
    const fileQ = "{url_q}";
    let page = 1;
    let scale = 1;
    let panX = 0;
    let panY = 0;
    let jumpTimer = null;
    let audioCtx = null;
    let dhunStep = 0;
    let muted = false;
    let tintIdx = 0;
    let fitWidth = false;

    const TINTS = [
      ["Standard", "none"],
      ["Warm Paper", "sepia(0.28) brightness(0.95)"],
      ["Dim Night", "brightness(0.78) contrast(1.06)"],
    ];

    const stageWrap = document.getElementById("stageWrap");
    const imgEl = document.getElementById("pageImg");
    const viewport = document.getElementById("viewport");
    const jumpEl = document.getElementById("jumpInput");
    const dlPdfBtn = document.getElementById("dlPdfBtn");
    const dlPngBtn = document.getElementById("dlPngBtn");
    const dlPdfText = document.getElementById("dlPdfText");
    const dlPngText = document.getElementById("dlPngText");
    const pillText = document.getElementById("pillText");
    const zoomText = document.getElementById("zoomText");
    const sheet = document.getElementById("sheet");
    const backdrop = document.getElementById("backdrop");

    const RADHE_NOTES = [523.25, 587.33, 659.25];

    function playRadheDhun() {{
      if (muted) return;
      try {{
        const Ctx = window.AudioContext || window.webkitAudioContext;
        if (!Ctx) return;
        if (!audioCtx) audioCtx = new Ctx();
        if (audioCtx.state === "suspended") audioCtx.resume();

        const now = audioCtx.currentTime;
        const freq = RADHE_NOTES[dhunStep % RADHE_NOTES.length];
        dhunStep += 1;

        const osc = audioCtx.createOscillator();
        osc.type = "sine";
        osc.frequency.setValueAtTime(freq, now);
        osc.frequency.exponentialRampToValueAtTime(freq * 1.006, now + 0.16);

        const overtone = audioCtx.createOscillator();
        overtone.type = "triangle";
        overtone.frequency.setValueAtTime(freq * 2, now);

        const overGain = audioCtx.createGain();
        overGain.gain.setValueAtTime(0.0001, now);
        overGain.gain.linearRampToValueAtTime(0.008, now + 0.04);
        overGain.gain.exponentialRampToValueAtTime(0.0001, now + 0.48);

        const filter = audioCtx.createBiquadFilter();
        filter.type = "lowpass";
        filter.frequency.setValueAtTime(1600, now);

        const gain = audioCtx.createGain();
        gain.gain.setValueAtTime(0.0001, now);
        gain.gain.linearRampToValueAtTime(0.032, now + 0.05);
        gain.gain.exponentialRampToValueAtTime(0.0004, now + 0.65);

        osc.connect(filter);
        overtone.connect(overGain);
        overGain.connect(filter);
        filter.connect(gain);
        gain.connect(audioCtx.destination);

        osc.start(now);
        overtone.start(now);
        osc.stop(now + 0.68);
        overtone.stop(now + 0.52);
      }} catch (_) {{}}
    }}

    function toggleMute() {{
      muted = !muted;
      document.getElementById("volLabel").textContent = muted ? "Muted" : "On";
      document.getElementById("volIcon").innerHTML = muted
        ? `{ICONS["vol_off"].replace('"', "'")}`
        : `{ICONS["vol_on"].replace('"', "'")}`;
    }}

    function cycleTint() {{
      tintIdx = (tintIdx + 1) % TINTS.length;
      const [label, filterVal] = TINTS[tintIdx];
      document.documentElement.style.setProperty("--tint", filterVal);
      document.getElementById("tintLabel").textContent = label;
    }}

    function toggleFitMode() {{
      fitWidth = !fitWidth;
      viewport.classList.toggle("fit-width", fitWidth);
      document.getElementById("fitLabel").textContent = fitWidth ? "Fit Width" : "Fit Page";
    }}

    async function copyPageLink() {{
      const url = `${{location.origin}}${{location.pathname}}#page=${{page}}`;
      history.replaceState(null, "", `#page=${{page}}`);
      try {{
        await navigator.clipboard.writeText(url);
        document.getElementById("linkLabel").textContent = "Copied";
      }} catch (_) {{
        document.getElementById("linkLabel").textContent = `#page=${{page}}`;
      }}
    }}

    async function toggleInfo() {{
      const box = document.getElementById("infoBox");
      if (box.style.display !== "none") {{
        box.style.display = "none";
        return;
      }}
      box.style.display = "block";
      box.textContent = `Page ${{page}} / ${{totalPages}} · Zoom ${{Math.round(scale * 100)}}% · Checking server...`;
      try {{
        const res = await fetch("/health");
        const h = await res.json();
        box.textContent = `Page ${{page}} / ${{totalPages}} · Zoom ${{Math.round(scale * 100)}}% · Free ${{h.free_gb}} GB · Cache ${{h.cache_mb}} MB · Streams ${{h.active_streams}}/${{h.max_streams}}`;
      }} catch (_) {{
        box.textContent = `Page ${{page}} / ${{totalPages}} · Zoom ${{Math.round(scale * 100)}}%`;
      }}
    }}

    function toggleSheet(open) {{
      sheet.classList.toggle("open", open);
      backdrop.classList.toggle("open", open);
    }}

    function clampPan() {{
      if (scale <= 1.01) {{
        panX = 0;
        panY = 0;
        return;
      }}
      const vw = viewport.clientWidth;
      const vh = viewport.clientHeight;
      const maxX = Math.max(40, (vw * (scale - 1)) * 0.55);
      const maxY = Math.max(40, (vh * (scale - 1)) * 0.55);
      panX = Math.min(maxX, Math.max(-maxX, panX));
      panY = Math.min(maxY, Math.max(-maxY, panY));
    }}

    function applyTransform() {{
      clampPan();
      imgEl.style.transform = `translate3d(${{panX.toFixed(1)}}px, ${{panY.toFixed(1)}}px, 0) scale(${{scale.toFixed(2)}})`;
      zoomText.textContent = `${{Math.round(scale * 100)}}%`;
      stageWrap.classList.toggle("zoomed", scale > 1.05);
    }}

    function setZoom(val, x = 0, y = 0) {{
      scale = Math.min(2.4, Math.max(1, +val.toFixed(2)));
      if (scale <= 1.01) {{
        panX = 0;
        panY = 0;
      }} else {{
        panX += x;
        panY += y;
      }}
      applyTransform();
    }}

    function adjZoom(delta) {{ setZoom(scale + delta, panX, panY); }}

    function prefetch(p) {{
      if (p >= 1 && p <= totalPages) {{
        const pre = new Image();
        pre.src = `/_pdf_page/${{fileQ}}?page=${{p}}&dpi=130`;
      }}
    }}

    function prefetchNeighbors(centerPage) {{
      [-2, -1, 1, 2].forEach((offset) => prefetch(centerPage + offset));
    }}

    function renderPage(target, syncInput = true, withSound = false) {{
      if (!totalPages) return;
      const nextPage = Math.min(Math.max(1, parseInt(target, 10) || 1), totalPages);
      const changed = nextPage !== page;
      page = nextPage;
      document.getElementById("counter").textContent = `${{page}} / ${{totalPages}}`;
      document.getElementById("prevBtn").disabled = page <= 1;
      document.getElementById("nextBtn").disabled = page >= totalPages;
      if (syncInput && document.activeElement !== jumpEl) jumpEl.value = page;
      document.getElementById("linkLabel").textContent = "Copy";

      if (withSound && changed) playRadheDhun();

      setZoom(1, 0, 0);
      viewport.classList.add("loading");
      document.getElementById("statusText").textContent = "Rendering";
      imgEl.alt = `Page ${{page}}`;
      imgEl.src = `/_pdf_page/${{fileQ}}?page=${{page}}&dpi=130`;

      dlPdfBtn.href = `/_pdf_page_pdf/${{fileQ}}?page=${{page}}`;
      dlPngBtn.href = `/_pdf_page/${{fileQ}}?page=${{page}}&dpi=160&download=1`;
      dlPdfText.textContent = `Page ${{page}} (PDF)`;
      dlPngText.textContent = `Page ${{page}} (PNG)`;
      pillText.textContent = `Save Page ${{page}}`;

      prefetchNeighbors(page);
    }}

    imgEl.addEventListener("load", () => {{
      viewport.classList.remove("loading");
      document.getElementById("statusText").textContent = "Ready";
    }});

    function step(delta) {{ renderPage(page + delta, true, true); }}

    jumpEl.addEventListener("input", () => {{
      clearTimeout(jumpTimer);
      const raw = jumpEl.value.trim();
      if (!raw) return;
      jumpTimer = setTimeout(() => renderPage(raw, false, true), 220);
    }});

    jumpEl.addEventListener("keydown", (e) => {{
      if (e.key === "Enter") {{
        clearTimeout(jumpTimer);
        renderPage(jumpEl.value, true, true);
      }}
    }});

    document.addEventListener("keydown", (e) => {{
      if (e.key === "Escape") toggleSheet(false);
      if (document.activeElement === jumpEl) return;
      if (e.key === "ArrowLeft") step(-1);
      if (e.key === "ArrowRight") step(1);
    }});

    let dragging = false;
    let moved = false;
    let startX = 0, startY = 0;
    let basePanX = 0, basePanY = 0;
    let lastTap = 0;
    let pinchStartDist = 0;
    let pinchStartScale = 1;

    function dist(t0, t1) {{
      return Math.hypot(t1.clientX - t0.clientX, t1.clientY - t0.clientY);
    }}

    viewport.addEventListener("touchstart", (e) => {{
      if (e.touches.length === 2) {{
        dragging = false;
        pinchStartDist = dist(e.touches[0], e.touches[1]);
        pinchStartScale = scale;
        return;
      }}
      if (e.touches.length === 1) {{
        const t = e.touches[0];
        dragging = true;
        moved = false;
        startX = t.clientX;
        startY = t.clientY;
        basePanX = panX;
        basePanY = panY;
      }}
    }}, {{ passive: true }});

    viewport.addEventListener("touchmove", (e) => {{
      if (e.touches.length === 2 && pinchStartDist > 0) {{
        e.preventDefault();
        const ratio = dist(e.touches[0], e.touches[1]) / pinchStartDist;
        scale = Math.min(2.4, Math.max(1, pinchStartScale * ratio));
        applyTransform();
        return;
      }}
      if (dragging && e.touches.length === 1 && scale > 1.02) {{
        e.preventDefault();
        const t = e.touches[0];
        const dx = t.clientX - startX;
        const dy = t.clientY - startY;
        if (Math.hypot(dx, dy) > 6) moved = true;
        panX = basePanX + dx;
        panY = basePanY + dy;
        applyTransform();
      }}
    }}, {{ passive: false }});

    viewport.addEventListener("touchend", (e) => {{
      if (e.touches.length < 2) pinchStartDist = 0;
      if (dragging && e.touches.length === 0) {{
        dragging = false;
        if (!moved) {{
          const now = Date.now();
          if (now - lastTap < 320) {{
            e.preventDefault();
            setZoom(scale > 1.05 ? 1 : 1.85, 0, 0);
            lastTap = 0;
          }} else {{
            lastTap = now;
          }}
        }}
      }}
    }}, {{ passive: false }});

    imgEl.addEventListener("dblclick", () => setZoom(scale > 1.05 ? 1 : 1.85, 0, 0));

    const hashMatch = location.hash.match(/page=(\d+)/);
    renderPage(hashMatch ? parseInt(hashMatch[1], 10) : 1, true, false);
  </script>
</body>
</html>"""
    return html_doc.encode("utf-8")


class HubHandler(SimpleHTTPRequestHandler):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=str(ROOT), **kwargs)

    def guess_type(self, path):
        ext = Path(path).suffix.lower()
        mapping = {
            ".mp4": "video/mp4",
            ".webm": "video/webm",
            ".mkv": "video/x-matroska",
            ".mov": "video/quicktime",
            ".png": "image/png",
            ".jpg": "image/jpeg",
            ".jpeg": "image/jpeg",
            ".webp": "image/webp",
            ".pdf": "application/pdf",
        }
        return mapping.get(ext, super().guess_type(path))

    def _stream_file_with_range(self, file_path: Path):
        global ACTIVE_STREAMS
        size = file_path.stat().st_size
        ctype = self.guess_type(str(file_path))
        range_hdr = self.headers.get("Range")

        start, end = 0, size - 1
        status = 200
        if range_hdr:
            m = re.match(r"bytes=(\d*)-(\d*)", range_hdr.strip())
            if m:
                g1, g2 = m.group(1), m.group(2)
                if g1 and g2:
                    start, end = int(g1), int(g2)
                elif g1 and not g2:
                    start = int(g1)
                elif not g1 and g2:
                    length = int(g2)
                    start = max(0, size - length)
                if start >= size or start > end:
                    self.send_response(416)
                    self.send_header("Content-Range", f"bytes */{size}")
                    self.end_headers()
                    return
                end = min(end, size - 1)
                status = 206

        length = end - start + 1
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("Content-Length", str(length))
        if status == 206:
            self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
        self.end_headers()

        if self.command == "HEAD":
            return

        STREAM_SEM.acquire()
        with STATS_LOCK:
            ACTIVE_STREAMS += 1
        try:
            with file_path.open("rb") as f:
                f.seek(start)
                remaining = length
                while remaining > 0:
                    data = f.read(min(CHUNK_SIZE, remaining))
                    if not data:
                        break
                    self.wfile.write(data)
                    remaining -= len(data)
        except (ConnectionResetError, ConnectionAbortedError, BrokenPipeError):
            pass
        finally:
            with STATS_LOCK:
                ACTIVE_STREAMS = max(0, ACTIVE_STREAMS - 1)
            STREAM_SEM.release()

    def do_HEAD(self):
        parsed = urlparse(self.path)
        path = unquote(parsed.path).lstrip("/")
        if path:
            target = safe_resolve_file(path)
            if target and target.suffix.lower() in VIDEO_EXTS:
                self._stream_file_with_range(target)
                return
        try:
            return super().do_HEAD()
        except (ConnectionResetError, ConnectionAbortedError, BrokenPipeError):
            pass

    def do_GET(self):
        parsed = urlparse(self.path)
        path = unquote(parsed.path)
        qs = parse_qs(parsed.query)

        if path == "/favicon.ico":
            self.send_response(200)
            self.send_header("Content-Type", "image/svg+xml")
            self.send_header("Content-Length", str(len(FAVICON_SVG)))
            self.end_headers()
            self.wfile.write(FAVICON_SVG)
            return

        if path == "/health":
            usage = shutil.disk_usage(str(ROOT))
            all_files = [p for p in ROOT.iterdir() if p.is_file() and p.name != "panda_hub.py"]
            with STATS_LOCK:
                streams_now = ACTIVE_STREAMS
            payload = {
                "status": "ok",
                "uptime_sec": int(time.time() - START_TIME),
                "free_gb": round(usage.free / (1024 ** 3), 2),
                "cache_mb": get_cache_size_mb(),
                "cache_limit_mb": CACHE_MAX_MB,
                "active_streams": streams_now,
                "max_streams": MAX_CONCURRENT_STREAMS,
                "video_count": sum(1 for p in all_files if p.suffix.lower() in VIDEO_EXTS),
                "pdf_count": sum(1 for p in all_files if p.suffix.lower() == ".pdf"),
                "root": str(ROOT),
                "ffmpeg": bool(FFMPEG),
            }
            raw = json.dumps(payload).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)
            return

        if path in ("/", "/index.html"):
            data = build_hub_html()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
            return

        if path.startswith("/_video_poster/"):
            video_name = path[len("/_video_poster/"):]
            video_path = safe_resolve_file(video_name, VIDEO_EXTS)
            poster_path = render_video_poster_jpg(video_path) if video_path else None
            if not poster_path or not poster_path.exists():
                self.send_error(404)
                return
            raw = poster_path.read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", "image/jpeg")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)
            return

        if path.startswith("/pdf-view/"):
            pdf_name = path[len("/pdf-view/"):]
            pdf_path = safe_resolve_file(pdf_name, {".pdf"})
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
            pdf_path = safe_resolve_file(pdf_name, {".pdf"})
            page_num = int(qs.get("page", ["1"])[0])
            dpi = int(qs.get("dpi", ["130"])[0])
            img_path = render_pdf_page_png(pdf_path, page_num - 1, dpi=dpi) if pdf_path else None
            if not img_path or not img_path.exists():
                self.send_error(404)
                return
            raw = img_path.read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", "image/png")
            if qs.get("download", ["0"])[0] == "1":
                self.send_header("Content-Disposition", f'attachment; filename="{pdf_path.stem}_page_{page_num}.png"')
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)
            return

        if path.startswith("/_pdf_page_pdf/"):
            pdf_name = path[len("/_pdf_page_pdf/"):]
            pdf_path = safe_resolve_file(pdf_name, {".pdf"})
            page_num = int(qs.get("page", ["1"])[0])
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

        rel = path.lstrip("/")
        if rel:
            target = safe_resolve_file(rel)
            if target and target.suffix.lower() in VIDEO_EXTS:
                self._stream_file_with_range(target)
                return

        try:
            return super().do_GET()
        except (ConnectionResetError, ConnectionAbortedError, BrokenPipeError):
            pass


if __name__ == "__main__":
    ThreadingHTTPServer(("0.0.0.0", 8000), HubHandler).serve_forever()
