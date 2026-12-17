"""Render static HTML to PDF without fetching any linked assets."""

import io

from pypdf import PdfReader
from pypdf.errors import PdfReadError

MAX_PDF_BYTES = 20_000_000
SLIDE_CSS = "@page { size: 1280px 720px !important; margin: 0 !important; }"


def check_pdf(data: bytes, *, slides: int | None) -> None:
    if not data.startswith(b"%PDF-") or len(data) > MAX_PDF_BYTES:
        raise ValueError("The PDF is missing, invalid or too large.")
    try:
        pages = PdfReader(io.BytesIO(data), strict=True).pages
        if not len(pages) or (slides is not None and len(pages) != slides):
            raise ValueError(f"The PDF has {len(pages)} pages; expected {slides or 'at least one'}.")
        for page in pages:
            width, height = float(page.mediabox.width), float(page.mediabox.height)
            if slides is not None and (height <= 0 or abs(width / height - 16 / 9) > 0.001 or page.rotation % 180):
                raise ValueError("Every PDF slide must be landscape 16:9.")
            if page.get_contents() is None:
                raise ValueError("The PDF has a blank page.")
    except PdfReadError as error:
        raise ValueError("The rendered PDF could not be opened.") from error


def render_pdf(text: str, *, slides: int | None) -> bytes:
    from weasyprint import CSS, HTML
    from weasyprint.urls import FatalURLFetchingError, URLFetcher

    class NoResources(URLFetcher):
        def fetch(self, url, headers=None):
            raise FatalURLFetchingError("PDF rendering permits only self-contained HTML; no fetched assets.")

    try:
        doc = HTML(string=text, url_fetcher=NoResources(), media_type="print")
        data = doc.write_pdf(stylesheets=[CSS(string=SLIDE_CSS)] if slides is not None else [])
    except FatalURLFetchingError as error:
        raise ValueError(str(error)) from error
    check_pdf(data, slides=slides)
    return data
