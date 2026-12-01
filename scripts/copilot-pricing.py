#!/usr/bin/env python3
"""Scrape Copilot prices into an offline, sortable HTML page (Python 3.10+).

    python3 scripts/copilot-pricing.py
    python3 scripts/copilot-pricing.py --output /path/to/pricing.html

Open the generated file in a browser. Click any column heading to sort.
Uses only the Python standard library; no server or installation needed.
"""

import argparse
from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal
from html import escape
from html.parser import HTMLParser
import os
from pathlib import Path
import re
import sys
import tempfile
from urllib.error import URLError
from urllib.request import Request, urlopen


SOURCE_URL = "https://docs.github.com/en/copilot/reference/copilot-billing/models-and-pricing"
PRICE_COLUMNS = {
    "input", "cached input", "cache write", "output", "text input",
    "cached text input", "image input", "cached image input", "image output",
    "minimum", "maximum", "approximate average per review",
}
MISSING = {"", "n/a", "not applicable", "—", "–", "-"}
VOID_TAGS = {
    "area", "base", "br", "col", "embed", "hr", "img", "input", "link",
    "meta", "param", "source", "track", "wbr",
}


def clean(text: str) -> str:
    return " ".join(text.split())


def parse_price(value: str) -> Decimal | None:
    value = clean(value)
    if value.lower() in MISSING:
        return None
    match = re.fullmatch(r"\$((?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?)(?: USD)?", value)
    if not match:
        raise ValueError(f"Unrecognized price: {value!r}")
    return Decimal(match[1].replace(",", ""))


@dataclass
class PricingData:
    models: list[dict[str, str]]
    reviews: list[dict[str, str]]
    notes: list[str]
    source_tables: int


class ArticleParser(HTMLParser):
    """Collect only article tables and explanatory text, never page navigation."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.depth = 0
        self.article_depth = None
        self.found_article = False
        self.block = None
        self.block_depth = None
        self.parts = []
        self.section = ""
        self.heading = ""
        self.table = None
        self.row = None
        self.cell = None
        self.cell_depth = None
        self.sup_depth = None
        self.tables = []
        self.notes = []

    def handle_starttag(self, tag, attrs):
        if tag not in VOID_TAGS:
            self.depth += 1
        attrs = dict(attrs)
        if attrs.get("id") == "article-contents":
            self.article_depth = self.depth
            self.found_article = True
        if self.article_depth is None:
            return
        if tag == "sup":
            self.sup_depth = self.depth
        if tag == "table":
            if self.table is not None:
                raise ValueError("Nested pricing table is unsupported")
            self.table = {"heading": self.heading or self.section, "rows": []}
        elif tag == "tr" and self.table is not None:
            self.row = []
        elif tag in {"th", "td"} and self.row is not None:
            if any(int(attrs.get(name, "1")) != 1 for name in ("colspan", "rowspan")):
                raise ValueError("Merged pricing cells are unsupported")
            self.cell = []
            self.cell_depth = self.depth
        elif self.table is None and tag in {"h2", "h3", "p", "li"} and self.block is None:
            self.block = tag
            self.block_depth = self.depth
            self.parts = []
        if tag == "br":
            self.handle_data(" ")

    def handle_endtag(self, tag):
        if tag in VOID_TAGS:
            return
        if self.article_depth is not None:
            if self.cell is not None and tag in {"th", "td"} and self.depth == self.cell_depth:
                self.row.append(clean("".join(self.cell)))
                self.cell = None
            elif tag == "tr" and self.row is not None:
                self.table["rows"].append(self.row)
                self.row = None
            elif tag == "table" and self.table is not None:
                self.tables.append(self.table)
                self.table = None
            if self.block is not None and self.depth == self.block_depth:
                text = clean("".join(self.parts)).replace("↩", "").strip()
                if self.block == "h2":
                    self.section = text
                    self.heading = ""
                elif self.block == "h3":
                    self.heading = text
                elif text:
                    context = self.heading or self.section
                    self.notes.append(f"{context}: {text}" if context else text)
                self.block = None
            elif tag in {"p", "li"} and self.block is not None:
                self.parts.append(" ")
            if self.depth == self.sup_depth:
                self.sup_depth = None
            if self.depth == self.article_depth:
                self.article_depth = None
        self.depth -= 1

    def handle_data(self, data):
        if self.article_depth is None or self.sup_depth is not None:
            return
        if self.cell is not None:
            self.cell.append(data)
        elif self.block is not None:
            self.parts.append(data)


def extract_pricing(document: str) -> PricingData:
    parser = ArticleParser()
    parser.feed(document)
    parser.close()
    if not parser.found_article or parser.article_depth is not None:
        raise ValueError("Article content not found or incomplete; the documentation structure may have changed")
    models, reviews = [], []
    for table in parser.tables:
        rows = [row for row in table["rows"] if any(row)]
        if not rows:
            raise ValueError("Table has no recognizable headers")
        headers, *body = rows
        keys = [header.lower() for header in headers]
        if len(set(keys)) != len(keys) or not all(headers):
            raise ValueError(f"Invalid table headers in {table['heading']!r}")
        is_model = "model" in keys
        is_review = set(keys) == {
            "review effort level", "typical range per review", "approximate average per review",
        }
        if not is_model and not is_review:
            raise ValueError(f"Unrecognized article table in {table['heading']!r}; refusing to omit potential costs")
        if is_model and not ({"input", "output"} <= set(keys) or {"text input", "image output"} <= set(keys)):
            raise ValueError(f"Unrecognized model pricing columns in {table['heading']!r}")
        for values in body:
            if len(values) != len(headers):
                raise ValueError(f"Inconsistent table row in {table['heading']!r}")
            row = dict(zip(headers, values))
            if is_model:
                for header, value in row.items():
                    if header.lower() in PRICE_COLUMNS:
                        parse_price(value)
                    elif "$" in value:
                        raise ValueError(f"Unsupported cost column: {header!r}")
                if not values[keys.index("model")] or not table["heading"]:
                    raise ValueError("Model or provider name is missing")
                models.append({"Provider": table["heading"], **row})
            else:
                review = dict(zip(keys, values))
                cost_range = review["typical range per review"]
                average = review["approximate average per review"]
                match = re.fullmatch(r"(\$[\d,.]+)(?: USD)? to (\$[\d,.]+)(?: USD)?", cost_range)
                if not match:
                    raise ValueError(f"Unrecognized review cost range: {cost_range!r}")
                minimum, maximum = match.groups()
                if parse_price(minimum) > parse_price(maximum):
                    raise ValueError("Review minimum exceeds maximum")
                parse_price(average)
                reviews.append({
                    "Review effort level": review["review effort level"],
                    "Minimum": minimum, "Maximum": maximum,
                    "Approximate average per review": average,
                })
    if not models or not reviews:
        raise ValueError("Expected model prices and review estimates; source structure may have changed")
    return PricingData(models, reviews, list(dict.fromkeys(parser.notes)), len(parser.tables))


SORT_SCRIPT = """
function compareValues(a, b, numeric, direction) {
  if (a === null || b === null) return a === b ? 0 : a === null ? 1 : -1;
  const result = numeric ? Number(a) - Number(b)
    : a.localeCompare(b, 'en', {numeric: true, sensitivity: 'base'});
  return direction * result;
}
document.querySelectorAll('th button').forEach(button => {
  button.addEventListener('click', () => {
    const heading = button.closest('th');
    const table = heading.closest('table');
    const index = heading.cellIndex;
    const numeric = heading.dataset.numeric === 'true';
    const direction = heading.getAttribute('aria-sort') === 'ascending' ? -1 : 1;
    table.querySelectorAll('th').forEach(th => th.setAttribute('aria-sort', 'none'));
    heading.setAttribute('aria-sort', direction === 1 ? 'ascending' : 'descending');
    const body = table.tBodies[0];
    const rows = Array.from(body.rows);
    const value = row => row.cells[index].dataset.missing === 'true' ? null
      : numeric ? row.cells[index].dataset.sort : row.cells[index].textContent;
    rows.sort((a, b) => compareValues(value(a), value(b), numeric, direction));
    body.append(...rows);
  });
});
"""


def render_table(rows: list[dict[str, str]], title: str, units: str) -> str:
    headers = list(dict.fromkeys(header for row in rows for header in row))
    headings = []
    for header in headers:
        numeric = str(header.lower() in PRICE_COLUMNS).lower()
        headings.append(
            f'<th scope="col" data-numeric="{numeric}" aria-sort="none">'
            f'<button type="button">{escape(header)}</button></th>'
        )
    body = []
    for row in rows:
        cells = []
        for header in headers:
            value = row.get(header, "")
            missing = value.lower() in MISSING
            sort_value = ""
            if header.lower() in PRICE_COLUMNS:
                price = parse_price(value)
                sort_value = "" if price is None else str(price)
            cells.append(
                f'<td data-missing="{str(missing).lower()}" data-sort="{escape(sort_value, quote=True)}">'
                f'{escape("N/A" if missing else value)}</td>'
            )
        body.append("<tr>" + "".join(cells) + "</tr>")
    return (
        '<div class="table-scroll" role="region" tabindex="0" '
        f'aria-label="{escape(title, quote=True)}"><table>'
        f'<caption>{escape(title)} — {escape(units)}</caption>'
        f'<thead><tr>{"".join(headings)}</tr></thead><tbody>{"".join(body)}</tbody></table></div>'
    )


def render_html(data: PricingData, fetched_at: str) -> str:
    notes = "".join(f"<li>{escape(note)}</li>" for note in data.notes)
    tables = render_table(data.models, "Model prices", "USD per 1 million tokens")
    tables += render_table(data.reviews, "Code-review estimates", "USD per review; excludes Actions minutes")
    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>GitHub Copilot pricing</title>
<style>
:root {{ color-scheme: light dark; font-family: system-ui, sans-serif; }}
body {{ margin: 0 auto; padding: 2rem; max-width: 1800px; line-height: 1.5; }}
a {{ color: light-dark(#0759bd, #80baff); }}
.table-scroll {{ overflow-x: auto; margin: 2rem 0; border: 1px solid #8886; border-radius: .5rem; }}
table {{ border-collapse: collapse; width: 100%; font-size: .9rem; font-variant-numeric: tabular-nums; }}
caption {{ text-align: left; padding: 1rem; font-weight: 650; font-size: 1.1rem; }}
th, td {{ text-align: left; padding: .65rem .8rem; border-bottom: 1px solid #8884; white-space: nowrap; }}
th {{ background: light-dark(#f0f3f6, #222830); }}
th button {{ font: inherit; font-weight: 650; color: inherit; cursor: pointer; background: none; border: 0; padding: .25rem; }}
th button::after {{ content: ' ↕'; opacity: .5; }}
th[aria-sort="ascending"] button::after {{ content: ' ↑'; opacity: 1; }}
th[aria-sort="descending"] button::after {{ content: ' ↓'; opacity: 1; }}
th[data-numeric="true"], td[data-sort]:not([data-sort=""]) {{ text-align: right; }}
td[data-missing="true"] {{ color: light-dark(#646b73, #a5adb5); }}
tbody tr:hover {{ background: #8881; }}
.notes li {{ margin: .6rem 0; }}
@media (max-width: 600px) {{ body {{ padding: 1rem; }} }}
</style></head><body>
<h1>GitHub Copilot pricing</h1>
<p>Source: <a href="{SOURCE_URL}">GitHub Docs — models and pricing</a><br>
Fetched: <time>{escape(fetched_at)}</time></p>
<p>Click a column heading to sort; click again to reverse. N/A means absent or not applicable, not zero.
Model tiers are separate rows. Image-generation prices use separate columns; they are not text-output prices.</p>
<p>{len(data.models)} model/tier rows · {len(data.reviews)} review estimates · {data.source_tables} source tables.</p>
{tables}
<h2>Pricing notes and conditions</h2><ul class="notes">{notes}</ul>
<script>{SORT_SCRIPT}</script>
</body></html>
"""


def fetch_document() -> str:
    request = Request(SOURCE_URL, headers={
        "User-Agent": "copilot-pricing-scraper/1.0 (Python urllib)",
        "Accept": "text/html",
    })
    with urlopen(request, timeout=30) as response:
        if response.headers.get_content_type() != "text/html":
            raise ValueError("Expected HTML from GitHub Docs")
        return response.read().decode(response.headers.get_content_charset() or "utf-8")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--output", type=Path, default=Path("copilot-pricing.html"), help="HTML output path (default: %(default)s)")
    args = parser.parse_args(argv)
    temporary = None
    try:
        data = extract_pricing(fetch_document())
        fetched_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
        document = render_html(data, fetched_at)
        output = args.output.expanduser().absolute()
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=output.parent, prefix=f".{output.name}.", suffix=".tmp", delete=False) as handle:
            temporary = Path(handle.name)
            handle.write(document)
        os.replace(temporary, output)
        temporary = None
    except (OSError, URLError, ValueError, UnicodeError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 1
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)
    print(f"Wrote {output} ({len(data.models)} model/tier rows, {len(data.reviews)} review estimates, {data.source_tables} source tables)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
