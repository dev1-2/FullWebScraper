#!/usr/bin/env python3
"""
Website Scraper - laedt eine komplette Website herunter (HTML, CSS, JS, Bilder, Fonts, etc.)
Verwendung: python scraper.py <URL> [Ausgabe-Ordner]
Beispiel:   python scraper.py https://example.com meine-website
"""

import os
import re
import sys
import time
import mimetypes
import hashlib
from urllib.parse import urlparse, urljoin, urldefrag, unquote
from pathlib import Path
from collections import deque

try:
    import requests
    from bs4 import BeautifulSoup
except ImportError:
    print("Fehlende Pakete. Bitte installieren mit:")
    print("  pip install requests beautifulsoup4")
    sys.exit(1)


HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                  "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
}

# Erweiterungen die NICHT besucht werden (keine HTML-Seiten)
SKIP_EXTENSIONS = {
    ".exe", ".zip", ".tar", ".gz", ".rar", ".7z", ".dmg", ".iso",
    ".mp4", ".avi", ".mov", ".mkv", ".flv", ".wmv",
    ".mp3", ".wav", ".ogg", ".flac",
    ".pdf", ".doc", ".docx", ".xls", ".xlsx", ".ppt", ".pptx",
}

# Erweiterungen die als Assets heruntergeladen werden (kein HTML-Crawling)
ASSET_EXTENSIONS = {
    ".css", ".js", ".png", ".jpg", ".jpeg", ".gif", ".svg", ".webp",
    ".ico", ".woff", ".woff2", ".ttf", ".eot", ".otf",
    ".json", ".xml", ".txt", ".map",
}


class WebsiteScraper:
    def __init__(self, start_url: str, output_dir: str, delay: float = 0.3):
        self.start_url = start_url.rstrip("/")
        parsed = urlparse(self.start_url)
        self.base_scheme = parsed.scheme
        self.base_netloc = parsed.netloc
        self.output_dir = Path(output_dir)
        self.delay = delay  # Sekunden zwischen Requests (fair gegenüber Server)
        self.session = requests.Session()
        self.session.headers.update(HEADERS)
        self.visited_urls: set = set()
        self.downloaded_files: dict = {}  # URL -> lokaler Pfad

    def is_same_domain(self, url: str) -> bool:
        parsed = urlparse(url)
        if parsed.scheme and parsed.scheme not in ("http", "https"):
            return False
        return parsed.netloc == self.base_netloc or parsed.netloc == ""

    def url_to_local_path(self, url: str) -> Path:
        """Konvertiert eine URL in einen lokalen Dateipfad."""
        parsed = urlparse(url)
        url_path = unquote(parsed.path)

        # Leerer Pfad oder nur "/"
        if not url_path or url_path == "/":
            return self.output_dir / "index.html"

        # Query-String als Teil des Dateinamens behandeln
        if parsed.query:
            safe_query = re.sub(r'[^\w\-_.]', '_', parsed.query)[:50]
            base, ext = os.path.splitext(url_path)
            url_path = f"{base}_{safe_query}{ext}"

        local = self.output_dir / url_path.lstrip("/")

        # Wenn kein Suffix (keine Dateiendung) -> index.html hinzufügen
        if not local.suffix:
            local = local / "index.html"

        return local

    def get_relative_path(self, from_file: Path, to_file: Path) -> str:
        """Berechnet den relativen Pfad von einer Datei zu einer anderen."""
        try:
            return os.path.relpath(to_file, from_file.parent).replace("\\", "/")
        except ValueError:
            return "/" + str(to_file.relative_to(self.output_dir)).replace("\\", "/")

    def download_file(self, url: str) -> Path | None:
        """Laedt eine Datei herunter und gibt den lokalen Pfad zurueck."""
        if url in self.downloaded_files:
            return self.downloaded_files[url]

        try:
            resp = self.session.get(url, timeout=15, stream=True)
            resp.raise_for_status()
        except Exception as e:
            print(f"  [FEHLER] {url}: {e}")
            return None

        local_path = self.url_to_local_path(url)

        # Content-Type prüfen für korrekte Dateiendung
        content_type = resp.headers.get("content-type", "")
        if not local_path.suffix:
            ext = mimetypes.guess_extension(content_type.split(";")[0].strip()) or ""
            if ext == ".jpe":
                ext = ".jpg"
            local_path = local_path.with_suffix(ext)

        local_path.parent.mkdir(parents=True, exist_ok=True)

        with open(local_path, "wb") as f:
            for chunk in resp.iter_content(chunk_size=8192):
                f.write(chunk)

        self.downloaded_files[url] = local_path
        print(f"  [OK] {url}")
        return local_path

    def rewrite_css(self, css_content: str, css_url: str) -> str:
        """Laedt Assets aus CSS (url(...)) herunter und schreibt Pfade um."""
        css_local = self.url_to_local_path(css_url)

        def replace_url(match):
            raw = match.group(1).strip().strip("'\"")
            if raw.startswith("data:") or raw.startswith("#"):
                return match.group(0)
            asset_url = urljoin(css_url, raw)
            if not self.is_same_domain(asset_url):
                return match.group(0)
            asset_local = self.download_file(asset_url)
            if asset_local is None:
                return match.group(0)
            rel = self.get_relative_path(css_local, asset_local)
            return f"url('{rel}')"

        return re.sub(r'url\(([^)]+)\)', replace_url, css_content)

    def process_html(self, html_content: str, page_url: str, local_html_path: Path) -> tuple[str, list]:
        """Parst HTML, laedt Assets herunter, gibt modifizierten HTML-Code und neue URLs zurueck."""
        soup = BeautifulSoup(html_content, "html.parser")
        new_page_urls = []

        # Respektiere <base href> Tag falls vorhanden, dann entfernen
        base_tag = soup.find("base", href=True)
        effective_base = base_tag["href"] if base_tag else page_url
        if base_tag:
            base_tag.decompose()  # <base> Tag entfernen, sonst überschreibt er lokale Pfade

        tag_attr_map = [
            ("img",    "src"),
            ("img",    "data-src"),
            ("script", "src"),
            ("source", "src"),
            ("source", "srcset"),
            ("link",   "href"),
            ("a",      "href"),
            ("video",  "src"),
            ("audio",  "src"),
            ("iframe", "src"),
        ]

        for tag_name, attr in tag_attr_map:
            for tag in soup.find_all(tag_name, **{attr: True}):
                raw_val = tag[attr]
                if not raw_val or raw_val.startswith("data:") or raw_val.startswith("#") or raw_val.startswith("mailto:") or raw_val.startswith("tel:") or raw_val.startswith("javascript:") or raw_val.startswith("about:"):
                    continue

                # srcset behandeln (mehrere URLs)
                if attr == "srcset":
                    parts = []
                    for entry in raw_val.split(","):
                        entry = entry.strip()
                        if not entry:
                            continue
                        pieces = entry.split()
                        src = pieces[0]
                        descriptor = " ".join(pieces[1:])
                        abs_url = urljoin(effective_base, src)
                        if self.is_same_domain(abs_url):
                            asset_local = self.download_file(abs_url)
                            if asset_local:
                                rel = self.get_relative_path(local_html_path, asset_local) 
                                src = rel
                        parts.append(f"{src} {descriptor}".strip())
                    tag[attr] = ", ".join(parts)
                    continue

                abs_url, _ = urldefrag(urljoin(effective_base, raw_val))

                if not self.is_same_domain(abs_url):
                    continue

                ext = Path(urlparse(abs_url).path).suffix.lower()

                # Link-Tags: CSS herunterladen und umschreiben
                if tag_name == "link" and tag.get("rel") and "stylesheet" in tag.get("rel", []):
                    asset_local = self.download_and_process_css(abs_url)
                    if asset_local:
                        rel = self.get_relative_path(local_html_path, asset_local)
                        tag[attr] = rel
                    continue

                # Anchor-Tags: HTML-Seiten zur Crawl-Queue hinzufügen
                if tag_name == "a":
                    if ext in SKIP_EXTENSIONS or ext in ASSET_EXTENSIONS:
                        # Asset-Link: direkt herunterladen
                        asset_local = self.download_file(abs_url)
                        if asset_local:
                            rel = self.get_relative_path(local_html_path, asset_local)
                            tag[attr] = rel
                    else:
                        new_page_urls.append(abs_url)
                        # Pfad schon mal vorausberechnen
                        future_local = self.url_to_local_path(abs_url)
                        rel = self.get_relative_path(local_html_path, future_local)
                        tag[attr] = rel
                    continue

                # Alle anderen Tags: Asset herunterladen
                asset_local = self.download_file(abs_url)
                if asset_local:
                    rel = self.get_relative_path(local_html_path, asset_local)
                    tag[attr] = rel

        # Inline-CSS umschreiben
        for style_tag in soup.find_all("style"):
            if style_tag.string:
                style_tag.string = self.rewrite_css(style_tag.string, page_url)

        # style-Attribute umschreiben
        for tag in soup.find_all(style=True):
            tag["style"] = self.rewrite_css(tag["style"], page_url)

        return str(soup), new_page_urls

    def download_and_process_css(self, url: str) -> Path | None:
        """Laedt eine CSS-Datei herunter und verarbeitet darin enthaltene Assets."""
        if url in self.downloaded_files:
            return self.downloaded_files[url]

        try:
            resp = self.session.get(url, timeout=15)
            resp.raise_for_status()
            resp.encoding = resp.apparent_encoding or "utf-8"
            css_content = resp.text
        except Exception as e:
            print(f"  [FEHLER CSS] {url}: {e}")
            return None

        css_content = self.rewrite_css(css_content, url)

        local_path = self.url_to_local_path(url)
        local_path.parent.mkdir(parents=True, exist_ok=True)

        with open(local_path, "w", encoding="utf-8") as f:
            f.write(css_content)

        self.downloaded_files[url] = local_path
        print(f"  [CSS] {url}")
        return local_path

    def scrape_page(self, url: str) -> list:
        """Scrapt eine HTML-Seite, gibt gefundene neue Seiten-URLs zurueck."""
        if url in self.visited_urls:
            return []
        self.visited_urls.add(url)

        print(f"\n[Seite] {url}")
        try:
            resp = self.session.get(url, timeout=15)
            resp.raise_for_status()
            resp.encoding = resp.apparent_encoding or "utf-8"
            html = resp.text
        except Exception as e:
            print(f"  [FEHLER] {e}")
            return []

        local_path = self.url_to_local_path(url)
        modified_html, new_urls = self.process_html(html, url, local_path)

        local_path.parent.mkdir(parents=True, exist_ok=True)
        with open(local_path, "w", encoding="utf-8") as f:
            f.write(modified_html)

        self.downloaded_files[url] = local_path

        # Nur gleiche Domain und noch nicht besucht
        return [u for u in new_urls if u not in self.visited_urls and self.is_same_domain(u)]

    def run(self):
        print(f"Starte Scraper fuer: {self.start_url}")
        print(f"Ausgabe-Ordner: {self.output_dir.resolve()}")
        print("-" * 60)

        self.output_dir.mkdir(parents=True, exist_ok=True)

        queue = deque([self.start_url])

        while queue:
            url = queue.popleft()
            if url in self.visited_urls:
                continue

            new_urls = self.scrape_page(url)
            for u in new_urls:
                if u not in self.visited_urls:
                    queue.append(u)

            if self.delay > 0:
                time.sleep(self.delay)

        print("\n" + "=" * 60)
        print(f"Fertig! {len(self.visited_urls)} Seiten, {len(self.downloaded_files)} Dateien heruntergeladen.")
        print(f"Gespeichert in: {self.output_dir.resolve()}")
        print(f"\nStarte lokalen Server mit:")
        print(f"  cd \"{self.output_dir.resolve()}\"")
        print(f"  python -m http.server 8080")
        print(f"Dann im Browser aufrufen: http://localhost:8080")


if __name__ == "__main__":
    if len(sys.argv) < 2:
        print(__doc__)
        print("\nBeispiel: python scraper.py https://example.com ausgabe-ordner")
        sys.exit(1)

    url = sys.argv[1]
    out = sys.argv[2] if len(sys.argv) > 2 else urlparse(url).netloc.replace(".", "_")
    delay = float(sys.argv[3]) if len(sys.argv) > 3 else 0.3

    scraper = WebsiteScraper(url, out, delay=delay)
    scraper.run()
