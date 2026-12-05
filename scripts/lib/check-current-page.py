#!/usr/bin/env python3
"""check-current-page.py: check links to the page you are on, in built HTML

Usage:
  check-current-page.py --root DIR --host HOST [--host HOST ...]
  check-current-page.py -h | --help

Lifecycle: read-only, makes no changes.

Reads every .html file under --root (a site's source or build output, as
served) and applies the rule in agent-kit docs/accessibility-patterns.md,
"A link to the page you are on", anywhere on the page, navigation or body
text:

  1. a link to the page itself has aria-current="page";
  2. aria-current="page" is only on a link (<a href>) to the page itself;
  3. at most one aria-current="page" per landmark (header, nav, main,
     aside, footer), so a header nav and a footer may each have one;
  4. aria-current holds a valid token.

Each file's URL comes from its path under --root: index.html is /,
about.html and about/index.html are both /about, and 404.html (or
404/index.html) has no URL, so nothing on it is current. Links are
compared after normalizing: /about, /about.html, /about/ and
https://HOST/about are one page. Links with a #fragment (a place in a
page, even /about#team on /about) or a ?query (a state of a page, such as
a search result) aren't links to the page itself, and nor are links to
other hosts.

Options:
  --root DIR    Directory holding the served HTML (e.g. src, dist)
  --host HOST   The site's host name, so absolute links to it are
                recognized; repeat for aliases (www.example.com)
  -h, --help    Show this help

Exits 0 when every page passes, 1 on a problem (one line each, as
path:line: text), 2 on a usage error.

Limits: it reads HTML as served, so navigation built by JavaScript in the
browser isn't seen, and nor is a single-page app's route change. Check
those in the browser.

Canonical copy: agent-kit scripts/check-current-page.py. Repos that run it
in CI keep a copy; update it here first, then copy it over.
"""

import argparse
import os
import sys
from html.parser import HTMLParser
from urllib.parse import urljoin, urlsplit

LANDMARKS = ('header', 'nav', 'main', 'aside', 'footer')
TOKENS = {'page', 'step', 'location', 'date', 'time', 'true', 'false'}
NOT_FOUND = {'404.html', '404/index.html'}


def normalize(url, hosts):
    """Path of a URL on this site, or None for another host or scheme."""
    parts = urlsplit(url)
    if parts.scheme not in ('http', 'https') or (parts.hostname or '').lower() not in hosts:
        return None
    path = parts.path or '/'
    if path.endswith('/index.html'):
        path = path[:-len('index.html')]
    elif path.endswith('.html'):
        path = path[:-len('.html')]
    if len(path) > 1 and path.endswith('/'):
        path = path[:-1]
    return path


class Page(HTMLParser):
    def __init__(self, label, relpath, hosts):
        super().__init__(convert_charrefs=True)
        self.label = label
        self.hosts = hosts
        self.base = f'https://{hosts[0]}/{relpath}'
        self.own = None if relpath in NOT_FOUND else normalize(self.base, hosts)
        self.landmarks = []      # open landmark elements, innermost last: (tag, line)
        self.current = {}        # (tag, line) of the landmark -> lines marked "page"
        self.problems = []

    def problem(self, text):
        line, _ = self.getpos()
        self.problems.append(f'{self.label}:{line}: {text}')

    def handle_starttag(self, tag, attrs):
        if tag in LANDMARKS:
            self.landmarks.append((tag, self.getpos()[0]))
        attrs = dict(attrs)
        current = attrs.get('aria-current')
        if current is not None and current.strip().lower() not in TOKENS:
            self.problem(f'aria-current="{current}" is not a valid token')
        is_page = current is not None and current.strip().lower() == 'page'
        href = attrs.get('href') if tag == 'a' else None

        if is_page:
            where = self.landmarks[-1] if self.landmarks else ('body', 0)
            self.current.setdefault(where, []).append(self.getpos()[0])
            if href is None:
                self.problem(f'aria-current="page" on <{tag}>: put it on the link (<a href>) to this page')

        if href is None:
            return
        resolved = urljoin(self.base, href)
        parts = urlsplit(resolved)
        if parts.fragment or parts.query:
            # #section is a place in a page, ?q=... a state of one; neither
            # is "the page" a navigation link points to.
            if is_page:
                self.problem(f'aria-current="page" on {href}: a link with a #fragment or ?query is not the page itself')
            return
        target = normalize(resolved, self.hosts)
        if target is not None and self.own is not None and target == self.own:
            if not is_page:
                self.problem(f'link to this page ({href}) lacks aria-current="page"')
        elif is_page and self.own is None:
            self.problem(f'aria-current="page" on {href}: this page has no URL of its own, so no link is current')
        elif is_page:
            self.problem(f'aria-current="page" on a link to another page ({href})')

    def handle_endtag(self, tag):
        tags = [t for t, _ in self.landmarks]
        if tag in LANDMARKS and tag in tags:
            idx = len(tags) - 1 - tags[::-1].index(tag)
            del self.landmarks[idx:]

    def finish(self):
        for where, lines in self.current.items():
            if len(lines) > 1:
                self.problems.append(
                    f'{self.label}: {len(lines)} aria-current="page" in the <{where[0]}> '
                    f'at line {where[1]} '
                    f'(lines {", ".join(map(str, lines))}); keep one per landmark')


def html_files(root):
    for folder, dirs, files in os.walk(root):
        dirs[:] = sorted(d for d in dirs if d not in ('node_modules', '.git'))
        for name in sorted(files):
            if name.endswith('.html'):
                yield os.path.join(folder, name)


def main():
    parser = argparse.ArgumentParser(add_help=False)
    parser.add_argument('--root')
    parser.add_argument('--host', action='append', default=[])
    parser.add_argument('-h', '--help', action='store_true')
    args, extra = parser.parse_known_args()
    if args.help:
        print(__doc__.strip())
        return 0
    if extra or not args.root or not args.host:
        print('usage: check-current-page.py --root DIR --host HOST [--host HOST ...] (see --help)', file=sys.stderr)
        return 2
    if not os.path.isdir(args.root):
        print(f'check-current-page.py: --root {args.root} is not a directory', file=sys.stderr)
        return 2

    hosts = [h.lower() for h in args.host]
    problems = []
    for path in html_files(args.root):
        relpath = os.path.relpath(path, args.root).replace(os.sep, '/')
        with open(path, encoding='utf-8') as handle:
            page = Page(path, relpath, hosts)
            page.feed(handle.read())
            page.close()
            page.finish()
            problems.extend(page.problems)
    for line in problems:
        print(line)
    return 1 if problems else 0


if __name__ == '__main__':
    sys.exit(main())
