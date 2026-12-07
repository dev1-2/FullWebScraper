# 🕸️ FullWebScraper

Mirror a complete website for offline viewing with a single command. The crawler follows every same-domain link, downloads HTML, CSS, JavaScript, images and fonts, and **rewrites all paths to local relative links**, so the copy works straight from your disk.

## Features

- Breadth-first crawl limited to the start domain
- Downloads assets referenced in HTML **and** inside CSS (`url(...)`)
- Rewrites links so the mirror works offline or with a simple local server
- Handles query strings, missing file extensions and `<base href>`
- Polite by default: configurable delay between requests

## Usage

```bash
pip install requests beautifulsoup4
python scraper.py https://example.com output-folder [delay-seconds]
```

Then preview the result:

```bash
cd output-folder
python -m http.server 8080
```

> Only mirror sites you own or are allowed to copy, and respect their `robots.txt` and terms of use.
