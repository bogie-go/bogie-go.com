# bogie-go.com

The website for [Bogie](https://github.com/bogie-go/bogie), built by a small
Python script (`build.py`, standard library only) and published to GitHub Pages
by `.github/workflows/pages.yml`.

    index.html      the front page
    book.html       the book, Bogie: How to Go from Zero to Production
    docs/           the docs, one page each; docs/index.html lists them
    guides/         step-by-step guides, one page each; guides/index.html lists them
    compare/        comparison pages (Bogie vs Gin, Go vs Rails, Rails plus Go)
    style.css       the one stylesheet, shared by every page
    fonts.css       the three self-hosted families under fonts/ (all OFL-licensed)
    bogie.webp      the mascot; favicon.png is the small one
    design/         the design mockup the site is ported from (open Main.dc.html
                    over a local server); the values to match live in its styles
    CNAME           bogie-go.com
    _includes/      the shared header, footer, and the Learn Go with AI buy card and next-step block
    sponsors.json   book sponsors for the homepage Supporters section
    go-with-ai/     the book Learn Go with AI (free to read online), one page per chapter plus the practice
                    answers. Generated from the book sources by gen_site.py (kept with the
                    book, outside this repo); edit the book, not these pages.
    build.py        fills the pages in and writes _site/

## Building

Pages are still plain HTML, with a few markers that `build.py` fills in:

- `<!-- @header -->`, `<!-- @footer -->`: the files in `_includes/`
- Each Learn Go with AI chapter page (`go-with-ai/<slug>/index.html`, not the
  table of contents) is wrapped as a book reader by `build.py`: the site header
  is omitted, a side column shows only the book's contents with a Back to book
  link, and the end of the chapter gets the buy card from
  `_includes/go-with-ai-buy-card.html` and then the Bogie next-step block from
  `_includes/go-with-ai-next-step.html`. A regenerate of those pages still
  picks this up.
- `<!-- @docs-start -->` / `<!-- @docs-end -->` around a guide's `<article>`:
  the left-hand guide menu and the previous/next links. The menu order and
  groups live in `NAV` at the top of `build.py`; add a new guide there.
- `<!-- @guide-start -->` / `<!-- @guide-end -->` around a page's `<article>` in
  `guides/` or `compare/`: the same anchors, "On this page", highlighting and
  Markdown copy as docs, without the sidebar or previous/next. Add a new guide
  to `GUIDES` in `build.py` (for llms.txt) and to `guides/index.html`; add a
  comparison page to `COMPARE` and to `compare/index.html`.
- `{{VERSION}}` (e.g. `v0.2.3`), `{{VERSION_NUM}}` (`0.2.3`), `{{SECTION}}`
- `<!-- @supporters -->` on the homepage, directly under the book mention:
  the Supporters block, built from `sponsors.json`. An empty list leaves
  the marker blank, so the section is not on the page.

The version is the latest Bogie tag from
`https://proxy.golang.org/github.com/bogie-go/bogie/@latest`. If that fetch
fails, `BOGIE_VERSION` from the environment or `FALLBACK_VERSION` in
`build.py` is used, so a build never breaks on the network.

    python3 build.py
    python3 -m http.server -d _site

The workflow builds and deploys on every push to `main`, once a day (so a new
Bogie release shows up within a day), and on demand from the Actions tab.
The build fails if any marker is left unfilled.

Each docs, guides and compare page also gets a Markdown copy
(`_site/docs/<slug>.md`, `_site/guides/<slug>.md`, `_site/compare/<slug>.md`),
converted by `build.py` from the rendered article, so it never drifts from the
HTML. The copies are not in `sitemap.xml`; `llms.txt` lists them at its
`<!-- @markdown-copies -->` marker, and the build checks them for stray tags.
