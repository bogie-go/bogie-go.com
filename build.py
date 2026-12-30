#!/usr/bin/env python3
"""Build bogie-go.com into _site/.

Pages are plain HTML with a few markers that this script fills in:
  <!-- @header --> / <!-- @footer -->     the shared _includes/*.html
  Learn Go with AI chapter pages get a reader layout, the buy card and
  _includes/go-with-ai-next-step.html (applied here; no marker in the chapter
  source, so a regenerate still gets them)
  <!-- @docs-start --> ... <!-- @docs-end -->  docs pages: sidebar + prev/next
  <!-- @guide-start --> ... <!-- @guide-end -->  guides/ and compare/ pages: no sidebar, no prev/next
  <!-- @script -->                         the one inline script (SCRIPT below), in the footer
  <!-- @supporters -->                     homepage book sponsors, from sponsors.json
  {{VERSION}} / {{VERSION_NUM}} / {{SECTION}}

Docs and guides pages also get an id and a "#" link on every <h2>/<h3>, and an
"On this page" list of the <h2>s, written into the HTML here (no JS needed for those).

The version is the latest tag from the Go module proxy. If that fetch fails,
BOGIE_VERSION or the last known version in FALLBACK_VERSION is used.

Every docs, guides and compare page also gets a Markdown copy, _site/<dir>/<slug>.md, converted here
from the rendered <article> (so it can never drift from the HTML). The .md files
are not in sitemap.xml; llms.txt lists them at its <!-- @markdown-copies --> marker.

sitemap.xml's <lastmod> for each page is the date of the last git commit that
touched the page's source file, and so is each page's JSON-LD "dateModified".
Without git (or history), the dates already written in sitemap.xml and in the
page are kept.

Fenced code blocks marked class="language-go" (and sh, sql, yaml, json)
are highlighted here, using the homepage's token classes, so the built
pages need no highlighter script and fetch nothing from another host.

Standard library only:  python3 build.py   (then serve _site/)
"""
import html, json, os, re, shutil, subprocess, sys, urllib.request
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import urljoin

ROOT = Path(__file__).resolve().parent
OUT = ROOT / "_site"
PROXY = "https://proxy.golang.org/github.com/bogie-go/bogie/@latest"
FALLBACK_VERSION = "v1.2.3"
SKIP = {"_site", "_includes", "build.py", "README.md", ".git", ".github", ".claude"}

# Sidebar order is also prev/next order.
NAV = [
    ("The App", [("getting-started", "Getting started"),
                 ("models", "Models and migrations"),
                 ("seeds", "Seeds"),
                 ("controllers", "Resources, controllers and routing"),
                 ("static-files", "Static files and error pages"),
                 ("authentication", "Authentication"),
                 ("authorization", "Authorization"),
                 ("services", "Services"),
                 ("jobs", "Background jobs"),
                 ("channels", "WebSocket channels"),
                 ("console", "Console and runner")]),
    ("Infra", [("configuration", "Configuration and credentials"),
               ("own-postgres", "Your own Postgres"),
               ("testing", "Testing and CI"),
               ("deploying", "Deploying"),
               ("upgrading", "Upgrading an app")]),
    ("Reference", [("conventions", "Conventions and agents"),
                   ("commands", "Command reference"),
                   ("releases", "Releases"),
                   ("from-rails", "Rails equivalents")]),
]
FLAT = [(slug, title, sec) for sec, items in NAV for slug, title in items]

# The guides/ section: task-first walkthroughs, one page each, listed on
# guides/index.html. Same anchors, highlighting and Markdown copy as docs, but
# no sidebar and no prev/next. Add a new guide here and to guides/index.html.
GUIDES = [
    ("backend-development-for-beginners", "Backend development for beginners: build your first web backend"),
    ("build-a-backend-for-your-app", "How to build a simple backend for your app"),
    ("go-rest-api-postgres", "Build a REST API with Go and Postgres"),
    ("automate-file-tasks-with-go", "Automate file tasks with a small Go program"),
    ("websocket-in-go", "WebSocket in Go: build a small chat server"),
    ("deploy-go-app-vps-kamal", "Golang Docker deploy to a VPS with Kamal"),
    ("sqlc-goose-golang", "sqlc golang and goose migrations: a Postgres tutorial"),
    ("golang-http-test", "Golang HTTP test: testing a REST API with httptest"),
    ("golang-cron-jobs", "Golang cron jobs: schedule tasks with cron and River"),
    ("openapi-golang", "OpenAPI in Go: Validate Your REST API With kin-openapi"),
    ("golang-http-server", "Golang HTTP Server: Build a JSON API With net/http"),
    ("golang-smtp-background-email", "Golang SMTP & River: Send Email in the Background"),
    ("postgres-soft-delete-sqlc", "Postgres Soft Delete With sqlc: archived_at & Indexes"),
    ("golang-docker", "Golang Docker: Multi-Stage Dockerfile With Compose"),
    ("postgres-many-to-many-sqlc", "Postgres Many-to-Many in Go with sqlc: Filters and Counts"),
]

# The compare/ section: standalone comparison pages, one page each, listed on
# compare/index.html. Same anchors, highlighting and Markdown copy as guides.
# Add a new page here and to compare/index.html.
COMPARE = [
    ("bogie-vs-gin", "Bogie vs plain Gin"),
    ("go-vs-rails-for-apis", "Go vs Rails for APIs"),
    ("rails-plus-go-service", "Rails plus a Go service"),
]


# The one script on the site, inlined by the footer's <!-- @script --> marker.
# Nothing is fetched. Home: the terminal's Copy button. Guides: a Copy button
# on every code block. Plus lightweight GA4 event hooks when gtag is loaded.
SCRIPT = r"""<script>
// The one script on the site: Copy buttons + GA4 event hooks. Nothing is fetched.
function track(name, params) {
  if (typeof gtag === 'function') gtag('event', name, params);
}
function copyButton(b, text) {
  b.addEventListener('click', async () => {
    const val = text() || '';
    try { await navigator.clipboard.writeText(val); b.textContent = 'Copied'; }
    catch (e) { b.textContent = 'Select it'; }
    if (/\b(go install|bogie new)\b/.test(val)) {
      track('copy_install', { command: val.trim().slice(0, 100), page_path: location.pathname });
    }
    setTimeout(() => { b.textContent = 'Copy'; }, 1600);
  });
}
for (const b of document.querySelectorAll('button.copy')) copyButton(b, () => b.dataset.copy);
for (const pre of document.querySelectorAll('.doc-main pre, .book-sample pre')) {
  const wrap = document.createElement('div'), b = document.createElement('button');
  wrap.className = 'codewrap';
  b.type = 'button'; b.className = 'copy copy-pre'; b.textContent = 'Copy';
  b.setAttribute('aria-label', 'Copy this code block');
  pre.replaceWith(wrap); wrap.append(pre, b);
  copyButton(b, () => pre.textContent.replace(/\n$/, ''));
}
document.addEventListener('click', (e) => {
  const a = e.target.closest('a[href]');
  if (!a) return;
  let u;
  try { u = new URL(a.href, location.href); } catch (_) { return; }
  const label = (a.textContent || '').trim().slice(0, 80);
  const host = u.hostname.replace(/^www\./, '');
  if (host === 'github.com' && u.pathname.startsWith('/bogie-go')) {
    track('outbound_github', { link_url: u.href, link_text: label, page_path: location.pathname });
  } else if (host === 'leanpub.com' || host === 'amazon.com') {
    track('outbound_book', { store: host.split('.')[0], link_url: u.href, link_text: label, page_path: location.pathname });
  } else if (u.origin === location.origin && (u.pathname === '/free-chapters.html' || u.pathname === '/go-with-ai/introduction/')) {
    track('free_chapters_click', { target: u.pathname, link_text: label, page_path: location.pathname });
  }
});
document.addEventListener('submit', (e) => {
  const f = e.target.closest('form.formkit-form');
  if (f) track('newsletter_submit', { form_id: f.dataset.svForm || '', page_path: location.pathname });
});
</script>"""

HEADING = re.compile(r'<h([23])((?: id="[^"]*")?)>(.*?)</h\1>', re.S)


def slugify(s):
    return re.sub(r"[^a-z0-9]+", "-", html.unescape(re.sub(r"<[^>]+>", "", s)).lower()).strip("-") or "section"


def anchors(article, slug):
    """Give every <h2>/<h3> an id and a hover "#" link; add an "On this page"
    list of the <h2>s after the intro paragraph. Releases keep their own ids."""
    if slug in ("releases", "index"):
        return article
    used = set(re.findall(r'\bid="([^"]+)"', article))
    toc = []

    def fix(m):
        level, idattr, inner = m.group(1), m.group(2), m.group(3)
        hid = idattr[5:-1] if idattr else None
        if not hid:
            base = hid = slugify(inner)
            n = 2
            while hid in used:
                hid, n = f"{base}-{n}", n + 1
            used.add(hid)
        if level == "2":
            toc.append((hid, re.sub(r"<[^>]+>", "", inner)))
        return (f'<h{level} id="{hid}">{inner}'
                f'<a class="anchor" href="#{hid}" aria-label="Link to this section"></a></h{level}>')

    article = HEADING.sub(fix, article)
    if len(toc) >= 3:
        items = "".join(f'<li><a href="#{i}">{t}</a></li>' for i, t in toc)
        nav = (f'<nav class="onpage" aria-label="On this page"><p class="onpage-h">On this page</p>'
               f'<ul>{items}</ul></nav>')
        # after the first paragraph that follows the <h1> (the intro)
        article = re.sub(r"(</h1>\s*<p>.*?</p>)", lambda m: m.group(1) + "\n" + nav, article, count=1, flags=re.S)
    return article


def latest_version():
    if os.environ.get("BOGIE_VERSION"):
        return os.environ["BOGIE_VERSION"]
    try:
        with urllib.request.urlopen(PROXY, timeout=10) as r:
            v = json.load(r)["Version"]
        if v.startswith("v"):
            return v
    except Exception as e:  # network, JSON, anything: never fail the build
        print(f"warning: version fetch failed ({e}); using {FALLBACK_VERSION}", file=sys.stderr)
    return FALLBACK_VERSION


def git_date(rel):
    """YYYY-MM-DD of the last commit touching rel, or None without git/history."""
    try:
        out = subprocess.run(["git", "log", "-1", "--format=%cs", "--", str(rel)],
                             cwd=ROOT, capture_output=True, text=True, timeout=10)
    except (OSError, subprocess.SubprocessError):
        return None
    d = out.stdout.strip()
    return d if out.returncode == 0 and re.fullmatch(r"\d{4}-\d{2}-\d{2}", d) else None


def sitemap(text):
    """Set each <url>'s <lastmod> to its source file's last commit date."""
    def fix(m):
        path = m.group(1).split("bogie-go.com", 1)[-1].lstrip("/")
        src = path + "index.html" if path == "" or path.endswith("/") else path
        d = git_date(src) if (ROOT / src).is_file() else None
        return m.group(0) if not d else re.sub(r"<lastmod>[^<]*</lastmod>", f"<lastmod>{d}</lastmod>", m.group(0))
    return re.sub(r"<url><loc>([^<]+)</loc>.*?</url>", fix, text)


def sidebar(current):
    out = ['<input type="checkbox" id="docnav-toggle" class="docnav-toggle">',
           '<label for="docnav-toggle" class="docnav-button">Docs menu</label>',
           '<aside class="docnav"><nav aria-label="Guide">',
           '<a class="docnav-home%s" href="/docs/">All docs</a>' % (" current" if current == "index" else "")]
    for sec, items in NAV:
        out.append(f'<p class="docnav-h">{html.escape(sec)}</p><ul>')
        for slug, title in items:
            cur = ' class="current" aria-current="page"' if slug == current else ""
            out.append(f'<li><a{cur} href="/docs/{slug}.html">{html.escape(title)}</a></li>')
        out.append("</ul>")
    out.append("</nav></aside>")
    return "\n".join(out)


def prevnext(current):
    slugs = [s for s, _, _ in FLAT]
    i = slugs.index(current) if current in slugs else -1
    prev = FLAT[i - 1] if i > 0 else None
    nxt = FLAT[i + 1] if i + 1 < len(FLAT) else None
    def cell(cls, label, item):
        if not item:
            return f'<div class="{cls}"></div>'
        return f'<div class="{cls}"><span class="label">{label}</span><a href="/docs/{item[0]}.html">{html.escape(item[1])}</a></div>'
    return f'<footer class="guide-nav">\n  {cell("prev", "Previous", prev)}\n  {cell("next", "Next", nxt)}\n</footer>'


def read_sponsors(path):
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as e:
        sys.exit(f"error: {path.name}: {e}")
    return data


def parse_sponsors(data, root):
    """Validate the book-sponsor list. Empty is valid and renders nothing."""
    if not isinstance(data, list):
        sys.exit("error: sponsors.json must be a list of sponsor objects")
    sponsors = []
    for i, item in enumerate(data):
        where = f"sponsors.json[{i}]"
        if not isinstance(item, dict):
            sys.exit(f"error: {where} must be an object")
        tier = item.get("tier")
        name = item.get("name")
        url = item.get("url")
        logo = item.get("logo")
        if not isinstance(tier, str) or tier.strip() not in ("presenting", "supporting"):
            sys.exit(f'error: {where}.tier must be "presenting" or "supporting"')
        tier = tier.strip()
        for key, val in (("name", name), ("url", url), ("logo", logo)):
            if not isinstance(val, str) or not val.strip():
                sys.exit(f"error: {where}.{key} must be a non-empty string")
        name, url, logo = name.strip(), url.strip(), logo.strip()
        if not url.startswith(("https://", "http://")):
            sys.exit(f"error: {where}.url must be an http(s) URL")
        logo_path = Path(logo)
        if logo_path.is_absolute() or ".." in logo_path.parts:
            sys.exit(f"error: {where}.logo must be a relative path inside this repo")
        full = (root / logo_path).resolve()
        if not full.is_relative_to(root.resolve()) or not full.is_file():
            sys.exit(f"error: {where}.logo not found: {logo}")
        sponsors.append({"tier": tier, "name": name, "url": url, "logo": logo})
    presenting = sum(s["tier"] == "presenting" for s in sponsors)
    supporting = sum(s["tier"] == "supporting" for s in sponsors)
    if presenting > 1:
        sys.exit("error: sponsors.json: only one presenting sponsor")
    if supporting > 3:
        sys.exit("error: sponsors.json: at most three supporting sponsors")
    return sponsors


def load_sponsors():
    return parse_sponsors(read_sponsors(ROOT / "sponsors.json"), ROOT)


def _sponsor_img(sponsor, height):
    return (f'<img src="{html.escape(sponsor["logo"], quote=True)}" '
            f'alt="{html.escape(sponsor["name"], quote=True)}" height="{height}">')


def supporters_markup(sponsors):
    """Homepage Supporters block. Empty list, and a tier with nobody in it, render nothing."""
    if not sponsors:
        return ""
    parts = []
    presenting = [s for s in sponsors if s["tier"] == "presenting"]
    supporting = [s for s in sponsors if s["tier"] == "supporting"]
    if presenting:
        s = presenting[0]
        parts.append(
            '    <div class="tier presenting">\n'
            '      <p class="eyebrow">Presenting Sponsor</p>\n'
            f'      <a href="{html.escape(s["url"], quote=True)}">\n'
            f'        {_sponsor_img(s, 64)}\n'
            f'        <span class="name" aria-hidden="true">{html.escape(s["name"])}</span>\n'
            '      </a>\n'
            '    </div>')
    if supporting:
        items = "\n".join(
            f'        <li><a href="{html.escape(s["url"], quote=True)}">{_sponsor_img(s, 32)}</a></li>'
            for s in supporting)
        parts.append(
            '    <div class="tier supporting">\n'
            '      <p class="eyebrow">Supporting Sponsors</p>\n'
            '      <ul class="logos">\n'
            f'{items}\n'
            '      </ul>\n'
            '    </div>')
    body = "\n".join(parts)
    return ('<section class="wrap supporters" id="supporters" aria-label="Supporters">\n'
            '  <div class="inner">\n'
            f'{body}\n'
            '  </div>\n'
            '</section>\n')


# Syntax highlighting for <pre><code class="language-..."> blocks.
# Emits the same token classes the homepage already uses (k/t/s/c/f/p).
# Stdlib only; class n is reserved for the homepage numbered rules.
def _span(cls, text):
    esc = html.escape(text)
    return f'<span class="{cls}">{esc}</span>' if cls else esc


GO_KW = {
    "break", "case", "chan", "const", "continue", "default", "defer", "else",
    "fallthrough", "for", "func", "go", "goto", "if", "import", "interface",
    "map", "package", "range", "return", "select", "struct", "switch", "type",
    "var",
}
GO_CONST = {"nil", "true", "false", "iota"}
GO_TYPES = {
    "any", "bool", "byte", "comparable", "complex64", "complex128", "error",
    "float32", "float64", "int", "int8", "int16", "int32", "int64", "rune",
    "string", "uint", "uint8", "uint16", "uint32", "uint64", "uintptr",
}

# :=  ...  <-  and the usual two-char ops, checked longest-first
GO_OPS = [
    "<<=", ">>=", "...", "&^=", "&&", "||", "<-", "<<", ">>", "&=", "|=", "^=",
    "+=", "-=", "*=", "/=", "%=", "==", "!=", "<=", ">=", ":=", "++", "--",
]


def highlight_go(src: str) -> str:
    out = []
    i, n = 0, len(src)
    after_func = False
    in_receiver = False
    recv_depth = 0
    prev_dot = False
    prev_was_ident = False
    expect_type = False

    def take_ws_punct_or_continue():
        nonlocal i, after_func, in_receiver, recv_depth
        return False

    while i < n:
        ch = src[i]
        if ch in " \t\r\n":
            j = i
            while i < n and src[i] in " \t\r\n":
                i += 1
            out.append(html.escape(src[j:i]))
            continue
        if src.startswith("//", i):
            j = i
            while i < n and src[i] != "\n":
                i += 1
            out.append(_span("c", src[j:i]))
            continue
        if src.startswith("/*", i):
            j = i
            k = src.find("*/", i + 2)
            i = n if k < 0 else k + 2
            out.append(_span("c", src[j:i]))
            continue
        if ch == "`":
            j = i
            k = src.find("`", i + 1)
            i = n if k < 0 else k + 1
            out.append(_span("s", src[j:i]))
            continue
        if ch == '"':
            j = i
            i += 1
            while i < n and src[i] != '"':
                if src[i] == "\\" and i + 1 < n:
                    i += 2
                else:
                    i += 1
            if i < n:
                i += 1
            out.append(_span("s", src[j:i]))
            continue
        if ch == "'":
            j = i
            i += 1
            while i < n and src[i] != "'":
                if src[i] == "\\" and i + 1 < n:
                    i += 2
                else:
                    i += 1
            if i < n:
                i += 1
            out.append(_span("s", src[j:i]))
            continue
        if ch.isalpha() or ch == "_":
            j = i
            i += 1
            while i < n and (src[i].isalnum() or src[i] == "_"):
                i += 1
            word = src[j:i]
            k = i
            while k < n and src[k] in " \t":
                k += 1
            if after_func and not in_receiver:
                out.append(_span("f", word))
                after_func = False
                prev_was_ident = False
                expect_type = False
            elif word == "func":
                out.append(_span("k", word))
                after_func = True
                prev_was_ident = False
                expect_type = False
            elif word in GO_KW:
                out.append(_span("k", word))
                prev_was_ident = False
                expect_type = False
            elif word in GO_CONST:
                out.append(_span("k", word))
                prev_was_ident = False
                expect_type = False
            elif word in GO_TYPES or (word[:1].isupper() and not prev_dot and not (k < n and src[k] == "(")):
                out.append(_span("t", word))
                prev_was_ident = False
                expect_type = False
            elif k < n and src[k] == "(":
                out.append(_span("f", word))
                prev_was_ident = False
                expect_type = False
            elif expect_type or prev_was_ident:
                # "name Type" in a signature, or a package.Type chain
                if word[:1].isupper() or word in GO_TYPES:
                    out.append(_span("t", word))
                    expect_type = False
                else:
                    out.append(html.escape(word))  # package name
                    expect_type = True
                prev_was_ident = False
            elif prev_dot:
                # gofmt writes Type{ for a composite literal and "field {" in if/for.
                if i < n and src[i] == "{":
                    out.append(_span("t", word))
                else:
                    out.append(html.escape(word))
                prev_was_ident = False
                expect_type = False
            else:
                out.append(html.escape(word))
                prev_was_ident = word[:1].islower()
                expect_type = False
            prev_dot = False
            continue
        if ch.isdigit() or (ch == "." and i + 1 < n and src[i + 1].isdigit()):
            j = i
            i += 1
            while i < n and (src[i].isalnum() or src[i] in "._"):
                i += 1
            out.append(html.escape(src[j:i]))
            prev_dot = False
            continue
        # punctuation / operators
        matched = None
        for op in GO_OPS:
            if src.startswith(op, i):
                matched = op
                break
        if matched is None:
            matched = src[i]
        # receiver tracking
        if matched == "(" and after_func and not in_receiver:
            # Could be the receiver, or func's params if the name was already
            # taken (handled above). If we still have after_func, this is a receiver
            # only when we haven't consumed the name — which means the next
            # ident hasn't been seen, so this '(' starts the receiver.
            in_receiver = True
            recv_depth = 1
        elif in_receiver:
            if matched == "(":
                recv_depth += 1
            elif matched == ")":
                recv_depth -= 1
                if recv_depth == 0:
                    in_receiver = False
        out.append(_span("p", matched))
        i += len(matched)
        prev_dot = matched == "."
        if matched == ".":
            # keep expect_type so package.Type stays a type
            prev_was_ident = False
        elif matched in ("*", "[", "]"):
            expect_type = True
            prev_was_ident = False
        else:
            # comma / open-paren often precede a name or a type; don't force it
            prev_was_ident = False
            if matched not in ( ",", "(", ")" ):
                expect_type = False
            # after ',', the next ident may be a param name (prev_was_ident path)
    return "".join(out)


SQL_KW = {
    "select", "from", "where", "insert", "into", "values", "update", "set",
    "delete", "create", "table", "index", "alter", "drop", "and", "or", "not",
    "as", "on", "join", "inner", "left", "right", "outer", "full", "cross",
    "returning", "with", "distinct", "order", "by", "group", "having", "limit",
    "offset", "union", "all", "null", "is", "in", "like", "between", "exists",
    "primary", "key", "default", "unique", "constraint", "references", "foreign",
    "if", "else", "then", "end", "case", "when", "over", "partition", "asc",
    "desc", "into", "values",
}


def highlight_sql(src: str) -> str:
    out = []
    i, n = 0, len(src)
    while i < n:
        if src.startswith("--", i):
            j = i
            while i < n and src[i] != "\n":
                i += 1
            out.append(_span("c", src[j:i]))
            continue
        if src.startswith("/*", i):
            j = i
            k = src.find("*/", i + 2)
            i = n if k < 0 else k + 2
            out.append(_span("c", src[j:i]))
            continue
        ch = src[i]
        if ch in " \t\r\n":
            j = i
            while i < n and src[i] in " \t\r\n":
                i += 1
            out.append(html.escape(src[j:i]))
            continue
        if ch in "'\"":
            q = ch
            j = i
            i += 1
            while i < n and src[i] != q:
                if src[i] == q and i + 1 < n and src[i + 1] == q:
                    i += 2
                elif src[i] == "\\" and i + 1 < n:
                    i += 2
                else:
                    i += 1
            if i < n:
                i += 1
            out.append(_span("s", src[j:i]))
            continue
        if ch.isalpha() or ch == "_":
            j = i
            i += 1
            while i < n and (src[i].isalnum() or src[i] == "_"):
                i += 1
            word = src[j:i]
            if word.lower() in SQL_KW:
                out.append(_span("k", word))
            else:
                out.append(html.escape(word))
            continue
        if ch.isdigit() or ch == "$":  # $1 placeholders
            j = i
            i += 1
            while i < n and (src[i].isalnum() or src[i] == "_"):
                i += 1
            out.append(html.escape(src[j:i]))
            continue
        out.append(_span("p", ch))
        i += 1
    return "".join(out)


def highlight_sh(src: str) -> str:
    out = []
    i, n = 0, len(src)
    at_cmd = True  # start of line / after | or && or ;
    while i < n:
        ch = src[i]
        if ch in " \t":
            j = i
            while i < n and src[i] in " \t":
                i += 1
            out.append(html.escape(src[j:i]))
            continue
        if ch == "\n":
            out.append("\n")
            i += 1
            at_cmd = True
            continue
        if ch == "#" and at_cmd or (ch == "#" and (i == 0 or src[i - 1] in " \t;")):
            # comment if # starts a token
            if at_cmd or src[i - 1] in " \t":
                j = i
                while i < n and src[i] != "\n":
                    i += 1
                out.append(_span("c", src[j:i]))
                continue
        if ch in "'\"":
            q = ch
            j = i
            i += 1
            while i < n and src[i] != q:
                if q == '"' and src[i] == "\\" and i + 1 < n:
                    i += 2
                else:
                    i += 1
            if i < n:
                i += 1
            out.append(_span("s", src[j:i]))
            at_cmd = False
            continue
        if ch == "$":
            # $ or $( or ${ or $var
            j = i
            i += 1
            if i < n and src[i] == "{":
                depth = 1
                i += 1
                while i < n and depth:
                    if src[i] == "{":
                        depth += 1
                    elif src[i] == "}":
                        depth -= 1
                    i += 1
            elif i < n and src[i] == "(":
                # leave $(...) as punct $ and (, let inner be scanned? For simplicity
                # take just $ here and let the rest scan.
                out.append(_span("p", "$"))
                continue
            elif i < n and (src[i].isalnum() or src[i] == "_"):
                i += 1
                while i < n and (src[i].isalnum() or src[i] == "_"):
                    i += 1
            out.append(_span("p", src[j:i]))
            at_cmd = False
            continue
        if ch.isalpha() or ch in "_./":
            j = i
            i += 1
            while i < n and (src[i].isalnum() or src[i] in "_./-"):
                i += 1
            word = src[j:i]
            if at_cmd:
                out.append(_span("f", word))
                at_cmd = False
            else:
                out.append(html.escape(word))
            continue
        # operators that reset command position
        if src.startswith("&&", i) or src.startswith("||", i) or src.startswith(">>", i) or src.startswith("<<", i):
            out.append(_span("p", src[i:i+2]))
            i += 2
            if src[i-2:i] in ("&&", "||"):
                at_cmd = True
            continue
        if ch in "|;":
            out.append(_span("p", ch))
            i += 1
            at_cmd = True
            continue
        out.append(_span("p", ch) if not ch.isdigit() else html.escape(ch))
        i += 1
        if ch not in " \t":
            # digits and other punct aren't commands
            if ch not in "|;":
                at_cmd = False
    return "".join(out)


def highlight_yaml(src: str) -> str:
    out = []
    for line in src.splitlines(keepends=True):
        if re.match(r"\s*#", line):
            out.append(_span("c", line) if not line.endswith("\n") else _span("c", line[:-1]) + "\n")
            # fix keepends
            continue
        # crude: comments at end, strings, keys
        m = re.match(r"^(\s*)([^:#\n][^\n]*?)(:)(\s*)(.*?)(\n?)$", line)
        if not m:
            # comment-only already handled; maybe blank or list
            if "#" in line:
                pre, _, rest = line.partition("#")
                # if # is in a string this is imperfect
                nl = "\n" if rest.endswith("\n") else ""
                rest = rest[:-1] if nl else rest
                out.append(html.escape(pre) + _span("c", "#" + rest) + nl)
            else:
                out.append(html.escape(line))
            continue
        indent, key, colon, sp, val, nl = m.groups()
        # value may have a comment
        comment = ""
        vm = re.match(r"(.*?)(\s+#.*)$", val)
        if vm and not (val.startswith("'") or val.startswith('"')):
            val, comment = vm.group(1), vm.group(2)
        val_html = val
        if val.startswith(("'", '"')):
            val_html = _span("s", val)
        elif val in ("true", "false", "null", "~"):
            val_html = _span("k", val)
        else:
            val_html = html.escape(val)
        out.append(
            html.escape(indent)
            + html.escape(key)
            + _span("p", colon)
            + html.escape(sp)
            + val_html
            + (_span("c", comment) if comment else "")
            + nl
        )
    return "".join(out)


def highlight_json(src: str) -> str:
    out = []
    i, n = 0, len(src)
    expect_key = False  # after { or ,
    # actually in JSON, after { or , at object level a string is a key
    # we'll style all strings as s; keys could be t — skip, keep simple: strings s, true/false/null k, punct p
    while i < n:
        ch = src[i]
        if ch in " \t\r\n":
            j = i
            while i < n and src[i] in " \t\r\n":
                i += 1
            out.append(html.escape(src[j:i]))
            continue
        if ch == '"':
            j = i
            i += 1
            while i < n and src[i] != '"':
                if src[i] == "\\" and i + 1 < n:
                    i += 2
                else:
                    i += 1
            if i < n:
                i += 1
            out.append(_span("s", src[j:i]))
            continue
        if ch.isalpha():
            j = i
            while i < n and src[i].isalpha():
                i += 1
            word = src[j:i]
            out.append(_span("k", word) if word in {"true", "false", "null"} else html.escape(word))
            continue
        if ch.isdigit() or ch == "-":
            j = i
            i += 1
            while i < n and (src[i].isdigit() or src[i] in ".eE+-"):
                i += 1
            out.append(html.escape(src[j:i]))
            continue
        out.append(_span("p", ch))
        i += 1
    return "".join(out)


HIGHLIGHTERS = {
    "go": highlight_go,
    "sh": highlight_sh,
    "shell": highlight_sh,
    "bash": highlight_sh,
    "sql": highlight_sql,
    "yaml": highlight_yaml,
    "yml": highlight_yaml,
    "json": highlight_json,
}

# Strip tags and unescape to recover source text from highlighted HTML
_TAG = re.compile(r"<[^>]+>")

def highlighted_plain(h: str) -> str:
    return html.unescape(_TAG.sub("", h))


def highlight_html(text: str) -> str:
    if 'class="language-' not in text:
        return text

    def repl(m):
        open_tag, lang, body, close = m.group(1), m.group(2), m.group(3), m.group(4)
        if "<span class=\"" in body:
            return m.group(0)
        fn = HIGHLIGHTERS.get(lang)
        if not fn:
            return m.group(0)
        raw = html.unescape(body)
        hi = fn(raw)
        if highlighted_plain(hi) != raw:
            # refuse to emit a mismatch; leave the block alone
            return m.group(0)
        return f"{open_tag}{hi}{close}"

    return re.sub(
        r'(<pre><code class="language-([a-z0-9+#-]+)">)(.*?)(</code></pre>)',
        repl,
        text,
        flags=re.S,
    )


def is_gwa_chapter(path):
    """True for go-with-ai/<slug>/index.html, not the table of contents."""
    rel = path.relative_to(ROOT) if path.is_absolute() else path
    return len(rel.parts) == 3 and rel.parts[0] == "go-with-ai" and rel.name == "index.html"


def split_gwa_h1(text):
    """Visually separate a chapter or appendix number from the title.

    The heading text is unchanged; only spans are added so the number can
    sit above the title. Headings such as Introduction are left as they are.
    """
    def repl(m):
        inner = m.group(1)
        if "gwa-chap-num" in inner:
            return m.group(0)
        raw = re.sub(r"<[^>]+>", "", inner)
        raw = html.unescape(raw).replace("\xa0", " ").strip()
        mm = re.match(r"^(Chapter \d+|Appendix [A-Z]):\s*(.+)$", raw)
        if not mm:
            return m.group(0)
        num, title = mm.group(1), mm.group(2)
        return (
            f'<h1><span class="gwa-chap-num">{html.escape(num)}</span>'
            f'<span class="gwa-chap-colon">: </span>'
            f'<span class="gwa-chap-title">{html.escape(title)}</span></h1>'
        )
    return re.sub(r"<h1>(.*?)</h1>", repl, text, count=1, flags=re.S)


def decorate_gwa_reader(text, inc):
    """Turn a generated chapter page into the book-reader layout.

    Applied at build time so a regenerate of the chapter HTML still gets
    the sidebar contents, Back to book link, buy card and Bogie block.
    Chapter body text is not edited.
    """
    def body_tag(m):
        attrs = m.group(1)
        if "gwa-reader" in attrs:
            return m.group(0)
        if 'class="' in attrs:
            return "<body" + attrs.replace('class="', 'class="gwa-reader ', 1) + ">"
        return '<body class="gwa-reader"' + attrs + ">"

    text, n = re.subn(r"<body([^>]*)>", body_tag, text, count=1)
    if n != 1:
        sys.exit("error: Learn Go with AI chapter has no <body> to mark as the reader")

    toc_m = re.search(r'<nav class="gwa-allpages"[^>]*>.*?</nav>', text, re.S)
    if not toc_m:
        sys.exit("error: Learn Go with AI chapter has no contents list (gwa-allpages)")
    toc = re.sub(
        r'<p class="onpage-h">.*?</p>',
        '<p class="onpage-h">Contents</p>',
        toc_m.group(0),
        count=1,
        flags=re.S,
    )
    text = text[:toc_m.start()] + text[toc_m.end():]
    text = re.sub(r"\s+(</article>)", r"\n\1", text, count=1)

    if "gwa-reader-shell" not in text:
        side = (
            '<div class="gwa-reader-shell">\n'
            '<aside class="gwa-reader-side">\n'
            '<a class="gwa-back" href="/go-with-ai/">Back to book</a>\n'
            f'<div class="gwa-toc-wide">{toc}</div>\n'
            '<details class="gwa-toc-drawer">\n'
            "<summary>Contents</summary>\n"
            f"{toc}\n"
            "</details>\n"
            "</aside>\n"
            '<div class="measure gwa-reader-main">\n'
        )
        if '<div class="measure">' not in text:
            sys.exit("error: Learn Go with AI chapter has no <div class=\"measure\"> to wrap as the reader")
        text = text.replace('<div class="measure">', side, 1)
        text, n = re.subn(r"</article>\s*</div>", "</article>\n</div>\n</div>", text, count=1)
        if n != 1:
            sys.exit("error: Learn Go with AI chapter has no closing measure div after </article>")

    text = split_gwa_h1(text)

    if "gwa-buy-card" not in text:
        idx = text.rfind("</article>")
        if idx == -1:
            sys.exit("error: Learn Go with AI chapter has no </article> to attach the buy card to")
        text = text[:idx] + inc["go-with-ai-buy-card"] + "\n" + text[idx:]
    if "gwa-next-step" not in text:
        idx = text.rfind("</article>")
        if idx == -1:
            sys.exit("error: Learn Go with AI chapter has no </article> to attach the next-step block to")
        text = text[:idx] + inc["go-with-ai-next-step"] + "\n" + text[idx:]
    return text


def nav_current(header, path):
    """Mark the top-nav link for the section this page is in with
    aria-current="page" (styled as an underline). Pages in no section,
    such as the homepage or team.html, get no mark."""
    rel = path.relative_to(ROOT).as_posix()
    if rel.startswith("docs/"):
        href = "/docs/"
    elif rel.startswith("guides/"):
        href = "/guides/"
    elif rel.startswith("compare/"):
        href = "/compare/"
    elif rel in ("book.html", "free-chapters.html"):
        href = "/book.html"
    elif rel.startswith("go-with-ai/"):
        href = "/go-with-ai/"
    else:
        return header
    if f'<a href="{href}">' not in header:
        sys.exit(f"error: the header has no nav link to {href}")
    return header.replace(f'      <a href="{href}">', f'      <a href="{href}" aria-current="page">', 1)


def render(path, text, inc, version, supporters=""):
    d = git_date(path.relative_to(ROOT))
    if d:  # same source as the sitemap's <lastmod>; the typed date is the fallback
        text = re.sub(r'"dateModified": "\d{4}-\d{2}-\d{2}"', f'"dateModified": "{d}"', text)
    if is_gwa_chapter(path):
        # Hide the site header on chapter pages; the reader sidebar has Back to book.
        text = text.replace("<!-- @header -->", "")
        text = text.replace("<!-- @footer -->", inc["footer"])
        text = decorate_gwa_reader(text, inc)
    else:
        text = text.replace("<!-- @header -->", nav_current(inc["header"], path)).replace("<!-- @footer -->", inc["footer"])
    text = text.replace("<!-- @script -->", SCRIPT)
    if path.name == "index.html":
        text = text.replace("<!-- @supporters -->", supporters)
    if "<!-- @docs-start -->" in text:
        slug = path.stem
        section = next((sec for s, _, sec in FLAT if s == slug), "Docs")
        text = text.replace("<!-- @docs-start -->",
                            f'<div class="doclayout">\n{sidebar(slug)}\n<div class="measure doc-main">', 1)
        text = re.sub(r"<article>.*?</article>", lambda m: anchors(m.group(0), slug), text, count=1, flags=re.S)
        text = re.sub(r"(<article>.*?</h1>)", lambda m: m.group(1) + "\n" + MD_LINK % slug, text, count=1, flags=re.S)
        text = re.sub(r'(<link rel="canonical" href="[^"]*">)',
                      lambda m: m.group(1) + '\n<link rel="alternate" type="text/markdown" href="%s/docs/%s.md">' % (SITE, slug),
                      text, count=1)
        text = text.replace("<!-- @docs-end -->", f"{prevnext(slug)}\n</div>\n</div>", 1)
        text = text.replace("{{SECTION}}", section)
    if "<!-- @guide-start -->" in text:
        slug = path.stem
        section = path.relative_to(ROOT).parts[0]
        if section not in ("guides", "compare"):
            sys.exit(f"error: <!-- @guide-start --> is only for guides/ and compare/, not {path.relative_to(ROOT)}")
        text = text.replace("<!-- @guide-start -->", '<div class="measure doc-main guide-main">', 1)
        text = re.sub(r"<article>.*?</article>", lambda m: anchors(m.group(0), slug), text, count=1, flags=re.S)
        text = re.sub(r"(<article>.*?</h1>)", lambda m: m.group(1) + "\n" + MD_LINK_IN % (section, slug), text, count=1, flags=re.S)
        text = re.sub(r'(<link rel="canonical" href="[^"]*">)',
                      lambda m: m.group(1) + '\n<link rel="alternate" type="text/markdown" href="%s/%s/%s.md">' % (SITE, section, slug),
                      text, count=1)
        text = text.replace("<!-- @guide-end -->", "</div>", 1)
    text = highlight_html(text)
    return text.replace("{{VERSION_NUM}}", version.lstrip("v")).replace("{{VERSION}}", version)


# ---- Markdown copies of the docs pages ------------------------------------

SITE = "https://bogie-go.com"
VOID = {"br", "hr", "img", "meta", "link", "input"}
BLOCK = {"p", "h1", "h2", "h3", "h4", "h5", "h6", "ul", "ol", "pre", "table", "blockquote", "hr",
         "div", "section", "article", "header", "footer", "figure", "li", "dl", "dt", "dd"}
MD_LINK_IN = '<p class="guide-eyebrow"><a href="/%s/%s.md">Markdown version</a></p>'
MD_LINK = MD_LINK_IN.replace("/%s/%s.md", "/docs/%s.md")


class Node:
    def __init__(self, tag, attrs):
        self.tag, self.attrs, self.kids = tag, dict(attrs), []

    @property
    def classes(self):
        return (self.attrs.get("class") or "").split()

    def text(self):
        return "".join(k if isinstance(k, str) else k.text() for k in self.kids)


class Tree(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.root = Node("root", [])
        self.stack = [self.root]

    def handle_starttag(self, tag, attrs):
        n = Node(tag, attrs)
        self.stack[-1].kids.append(n)
        if tag not in VOID:
            self.stack.append(n)

    def handle_startendtag(self, tag, attrs):
        self.stack[-1].kids.append(Node(tag, attrs))

    def handle_endtag(self, tag):
        for i in range(len(self.stack) - 1, 0, -1):
            if self.stack[i].tag == tag:
                del self.stack[i:]
                return

    def handle_data(self, data):
        self.stack[-1].kids.append(data)


def dropped(n):
    """Page chrome, not content."""
    c = n.classes
    return (n.tag in ("script", "style", "button", "aside", "input", "label", "svg", "head")
            or (n.tag == "nav" and "onpage" in c)
            or (n.tag == "a" and "anchor" in c)
            or (n.tag == "footer" and "guide-nav" in c)
            or (n.tag == "p" and "guide-eyebrow" in c))


def wrap(mark, s):
    """Put mark round s, keeping leading/trailing spaces outside it."""
    core = s.strip()
    if not core:
        return s
    return s[:len(s) - len(s.lstrip())] + mark + core + mark + s[len(s.rstrip()):]


def code_span(text):
    text = re.sub(r"\s*\n\s*", " ", text)
    run = max([len(m) for m in re.findall(r"`+", text)], default=0)
    if not run:
        return "`" + text + "`"
    return "`" * (run + 1) + " " + text + " " + "`" * (run + 1)


def escape(t):
    t = t.replace("\\", "\\\\").replace("*", "\\*").replace("<", "\\<").replace("`", "\\`")
    return re.sub(r"(?<![A-Za-z0-9])_|_(?![A-Za-z0-9])", r"\\_", t)


class Markdown:
    def __init__(self, page_url):
        self.url = page_url
        self.cell = False

    def inline(self, kids):
        out = []
        for k in kids:
            if isinstance(k, str):
                out.append(escape(re.sub(r"\s+", " ", k)))
                continue
            if dropped(k):
                continue
            t = k.tag
            if t == "code":
                out.append(code_span(k.text()))
            elif t in ("strong", "b"):
                out.append(wrap("**", self.inline(k.kids)))
            elif t in ("em", "i"):
                out.append(wrap("*", self.inline(k.kids)))
            elif t == "br":
                out.append(" " if self.cell else "  \n")
            elif t == "a":
                inner = self.inline(k.kids).strip()
                href = (k.attrs.get("href") or "").strip()
                if not href or not inner:
                    out.append(inner)
                else:
                    out.append("[%s](%s)" % (inner, self.link(href)))
            elif t == "span" and "badge-breaking" in k.classes:
                out.append("**%s**" % k.text().strip())
            elif t in BLOCK:  # block inside inline context (a table cell): flatten
                out.append(" " + " ".join(self.blocks([k])).replace("\n", " ") + " ")
            else:  # unknown tags (span, ...): keep the text
                out.append(self.inline(k.kids))
        return "".join(out)

    def link(self, href):
        u = urljoin(self.url, href)
        return u.replace(" ", "%20").replace("(", "%28").replace(")", "%29")

    def para(self, buf):
        s = re.sub(r" +", " ", "".join(buf)).strip()
        return re.sub(r"^(#{1,6} |[-+] |\d+[.)] |> )", lambda m: "\\" + m.group(1), s)

    def blocks(self, kids):
        """Child nodes -> list of Markdown blocks (strings)."""
        out, buf = [], []

        def flush():
            if buf:
                p = self.para([self.inline(buf)])
                if p:
                    out.append(p)
                buf.clear()

        for k in kids:
            if not isinstance(k, str) and dropped(k):
                continue
            if isinstance(k, str) or k.tag not in BLOCK:
                buf.append(k)
                continue
            flush()
            t = k.tag
            if t in ("h2", "h3", "h4", "h5", "h6"):
                text = self.para([self.inline(k.kids)])
                if text:
                    out.append("#" * int(t[1]) + " " + text)
            elif t == "h1":
                continue
            elif t == "p":
                p = self.para([self.inline(k.kids)])
                if p:
                    out.append(p)
            elif t == "pre":
                out.append(self.fence(k.text()) if not self.cell else code_span(k.text().strip()))
            elif t in ("ul", "ol"):
                out.append(self.list(k))
            elif t == "table":
                out.append(self.table(k))
            elif t == "hr":
                out.append("---")
            elif t == "blockquote":
                inner = "\n\n".join(self.blocks(k.kids))
                out.append("\n".join(("> " + l).rstrip() for l in inner.split("\n")))
            else:  # div, section, li, dl, ...: just their content
                out.extend(self.blocks(k.kids))
        flush()
        return [b for b in out if b]

    def fence(self, text):
        text = text[1:] if text.startswith("\n") else text
        text = text[:-1] if text.endswith("\n") else text
        run = max([len(m) for m in re.findall(r"`{3,}", text)], default=0)
        f = "`" * max(3, run + 1)
        return f"{f}\n{text}\n{f}"

    def list(self, node):
        items, n = [], 0
        for li in node.kids:
            if isinstance(li, str) or li.tag != "li":
                continue
            n += 1
            marker = f"{n}. " if node.tag == "ol" else "- "
            parts = self.blocks(li.kids)
            body = ""
            for i, b in enumerate(parts):
                if i:
                    body += "\n" if re.match(r"(- |\d+\. )", b) else "\n\n"
                body += b
            pad = " " * len(marker)
            lines = body.split("\n")
            items.append(marker + "\n".join(lines[:1] + [(pad + l) if l else l for l in lines[1:]]))
        return "\n".join(items)

    def table(self, node):
        rows = []

        def walk(n):
            for k in n.kids:
                if isinstance(k, str):
                    continue
                if k.tag == "tr":
                    rows.append([c for c in k.kids if not isinstance(c, str) and c.tag in ("th", "td")])
                elif k.tag in ("thead", "tbody", "tfoot"):
                    walk(k)
        walk(node)
        if not rows:
            return ""
        self.cell = True
        try:
            grid = [[re.sub(r"\s+", " ", " ".join(self.blocks(c.kids))).strip().replace("|", "\\|") for c in r]
                    for r in rows]
        finally:
            self.cell = False
        width = max(len(r) for r in grid)
        grid = [r + [""] * (width - len(r)) for r in grid]
        if not all(c.tag == "th" for c in rows[0]):
            grid.insert(0, [""] * width)
        line = lambda r: "| " + " | ".join(r) + " |"
        return "\n".join([line(grid[0]), "| " + " | ".join(["---"] * width) + " |"] + [line(r) for r in grid[1:]])


def to_markdown(article, slug, section="docs"):
    """The rendered <article> -> Markdown text."""
    tree = Tree()
    tree.feed(article)
    tree.close()
    h1 = []

    def find(n):
        for k in n.kids:
            if not isinstance(k, str):
                if k.tag == "h1":
                    h1.append(k)
                else:
                    find(k)
    find(tree.root)
    if not h1:
        sys.exit(f"error: no <h1> in {section}/{slug}.html")
    url = f"{SITE}/{section}/" if slug == "index" else f"{SITE}/{section}/{slug}.html"  # the canonical URL
    md = Markdown(url)
    title = md.para([md.inline(h1[0].kids)])
    body = md.blocks(tree.root.kids)
    return "\n\n".join([f"# {title}", f"Source: {url}"] + body).rstrip() + "\n"


def check_markdown(rel, md):
    """Fail the build on stray tags or relative links in a .md file."""
    prose = re.sub(r"^(`{3,}).*?^\1`*$", "", md, flags=re.S | re.M)  # fenced blocks
    prose = re.sub(r"(`+)[^`].*?\1", "", prose, flags=re.S)           # inline code
    stray = re.findall(r"(?<!\\)<[A-Za-z/!][^\n]{0,30}", prose)
    bad = [l for l in re.findall(r"\]\(([^)]*)\)", prose) if not l.startswith(("https://", "http://", "mailto:"))]
    if stray or bad:
        sys.exit(f"error: {rel}: stray tags {stray[:3]} / relative links {bad[:3]}")


def markdown_copies_list():
    pages = [("index", "Working on a Bogie app")] + [(s, t) for s, t, _ in FLAT]
    lines = [f"- [{t}]({SITE}/docs/{s}.md)" for s, t in pages]
    guides = [("index", "Articles: step-by-step Go walkthroughs")] + GUIDES
    lines += [f"- [{t}]({SITE}/guides/{s}.md)" for s, t in guides]
    compares = [("index", "Compare: Bogie, Gin and Rails")] + COMPARE
    lines += [f"- [{t}]({SITE}/compare/{s}.md)" for s, t in compares]
    return "\n".join(lines)



def build_llms_full(llms_txt_rendered):
    """Build /llms-full.txt by combining rendered llms.txt with all generated Markdown pages."""
    ordered = (
        [("docs", "index")] + [("docs", slug) for slug, _, _ in FLAT]
        + [("guides", "index")] + [("guides", slug) for slug, _ in GUIDES]
        + [("compare", "index")] + [("compare", slug) for slug, _ in COMPARE]
    )
    parts = [llms_txt_rendered.rstrip()]
    for section, slug in ordered:
        md_path = OUT / section / f"{slug}.md"
        if not md_path.is_file():
            sys.exit(f"error: llms-full.txt expected {md_path.relative_to(OUT)}")
        parts.append(f"\n---\n\nSource: {SITE}/{section}/" + ("" if slug == "index" else f"{slug}.html") + "\n\n" + md_path.read_text().strip())
    return "\n".join(parts) + "\n"


def main():
    version = latest_version()
    if "<!-- @supporters -->" not in (ROOT / "index.html").read_text(encoding="utf-8"):
        sys.exit("error: index.html is missing <!-- @supporters -->")
    supporters = supporters_markup(load_sponsors())
    inc = {n: (ROOT / "_includes" / f"{n}.html").read_text().rstrip("\n")
           for n in ("header", "footer", "go-with-ai-next-step", "go-with-ai-buy-card")}
    for slug, _ in GUIDES:
        if not (ROOT / "guides" / f"{slug}.html").is_file():
            sys.exit(f"error: GUIDES lists guides/{slug}.html, which does not exist")
    for slug, _ in COMPARE:
        if not (ROOT / "compare" / f"{slug}.html").is_file():
            sys.exit(f"error: COMPARE lists compare/{slug}.html, which does not exist")
    if OUT.exists():
        shutil.rmtree(OUT)
    llms_rendered = None
    for src in ROOT.rglob("*"):
        rel = src.relative_to(ROOT)
        if rel.parts[0] in SKIP or src.is_dir() or rel == Path("sponsors.json"):
            continue
        dst = OUT / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        if src.suffix == ".html" and rel.parts[0] != "design":
            out = render(src, src.read_text(), inc, version, supporters)
            left = [m for m in ("{{VERSION}}", "{{VERSION_NUM}}", "{{SECTION}}", "<!-- @") if m in out]
            if left:
                sys.exit(f"error: unfilled {left} in {rel}")
            if "KIT_FORM_" in out:  # placeholders in _includes/go-with-ai-kit-form.html; that file is skipped until the form is wired back in
                sys.exit(f"error: {rel}: set the Kit form id and uid (KIT_FORM_ID / KIT_FORM_UID)")
            if is_gwa_chapter(src):
                if "gwa-next-step" not in out or 'href="/book.html"' not in out:
                    sys.exit(f"error: {rel}: missing the Bogie next-step block")
                if "gwa-buy-card" not in out or "Enjoying it?" not in out:
                    sys.exit(f"error: {rel}: missing the paperback/Kindle buy card")
                if out.find("gwa-buy-card") > out.find("gwa-next-step"):
                    sys.exit(f"error: {rel}: the buy card must come before the Bogie next-step block")
                if 'class="gwa-reader"' not in out or "Back to book" not in out or "gwa-reader-side" not in out:
                    sys.exit(f"error: {rel}: missing the book-reader layout")
                if 'class="topnav"' in out:
                    sys.exit(f"error: {rel}: the site header should not be on chapter pages")
                if "amazon.com/dp/B0HSW3G1MX" not in out or "amazon.com/dp/B0H4WZNZ92" not in out:
                    sys.exit(f"error: {rel}: buy card is missing the Amazon paperback or Kindle link")
            elif rel == Path("go-with-ai/index.html"):
                if "gwa-next-step" in out:
                    sys.exit(f"error: {rel}: the next-step block belongs on chapter pages, not the table of contents")
                if "gwa-cover-card" not in out:
                    sys.exit(f"error: {rel}: missing the Get the book cover cards")
                if "gwa-download" in out or "Get the free PDF" in out or "Get the free EPUB" in out:
                    sys.exit(f"error: {rel}: free EPUB/PDF download buttons must not be on the page")
            dst.write_text(out)
            if rel.parts[0] in ("docs", "guides", "compare"):
                m = re.search(r"<article>.*?</article>", out, re.S)
                if not m or 'rel="alternate" type="text/markdown"' not in out:
                    sys.exit(f"error: {rel}: no <article> or no Markdown alternate link")
                md = to_markdown(m.group(0), src.stem, rel.parts[0])
                check_markdown(rel.with_suffix(".md"), md)
                dst.with_suffix(".md").write_text(md)
        elif rel == Path("sitemap.xml"):
            dst.write_text(sitemap(src.read_text()))
            if ".md" in dst.read_text():
                sys.exit("error: the .md copies must not be in sitemap.xml")
        elif rel == Path("llms.txt"):
            txt = src.read_text()
            if "<!-- @markdown-copies -->" not in txt:
                sys.exit("error: llms.txt has no <!-- @markdown-copies --> marker")
            txt = txt.replace("<!-- @markdown-copies -->", markdown_copies_list())
            if "@markdown-copies" in txt:
                sys.exit("error: llms.txt marker left unreplaced")
            dst.write_text(txt)
            llms_rendered = txt
        else:
            shutil.copy2(src, dst)
    if llms_rendered is None:
        sys.exit("error: llms.txt was not processed")
    (OUT / "llms-full.txt").write_text(build_llms_full(llms_rendered))
    print(f"built {OUT.relative_to(ROOT)}/ with Bogie {version}")


if __name__ == "__main__":
    main()
