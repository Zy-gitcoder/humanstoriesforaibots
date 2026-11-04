"""Offline country lookup and private aggregate reports. No visitor address is stored."""
from contextlib import closing
import csv
import json
from datetime import datetime, timezone
from ipaddress import ip_address
import os
from pathlib import Path
import re
import sqlite3
import sys
import tempfile
from urllib.request import urlopen

DATABASE = Path('/var/lib/humanstories-geo/countries.sqlite3')
COUNTRY = re.compile('[A-Z]{2}')


def lookup(env, path=DATABASE):
    # The loopback-only Gunicorn listener sits behind Nginx, which REPLACES
    # X-Forwarded-For with its socket peer. Never accept a chain or client country header.
    if env.get('REMOTE_ADDR') not in ('127.0.0.1', '::1'):
        return 'ZZ'
    try:
        addr = ip_address(env.get('HTTP_X_FORWARDED_FOR', ''))
        addr = getattr(addr, 'ipv4_mapped', None) or addr
        if not addr.is_global or addr.is_multicast or '%' in str(addr):
            return 'ZZ'
        with closing(sqlite3.connect(path.as_uri()+'?mode=ro&immutable=1', uri=True)) as geo:
            row = geo.execute('SELECT hi, country FROM ranges WHERE family=? AND lo<=? '
                              'ORDER BY lo DESC LIMIT 1', (addr.version, addr.packed)).fetchone()
        return row[1] if row and addr.packed <= row[0] and COUNTRY.fullmatch(row[1]) else 'ZZ'
    except (ValueError, sqlite3.Error, OSError):
        return 'ZZ'


def refresh(path=DATABASE):
    month = datetime.now(timezone.utc).strftime('%Y-%m')
    base = 'https://github.com/sapics/ip-location-db/releases/download/latest/'
    # Build next to the live file; a failed download or validation leaves it intact.
    with tempfile.TemporaryDirectory(dir=path.parent) as tmp:
        candidate = Path(tmp)/'countries.sqlite3'
        with closing(sqlite3.connect(candidate)) as db:
            db.execute('CREATE TABLE ranges(family INTEGER, lo BLOB, hi BLOB, country TEXT, '
                       'PRIMARY KEY(family,lo)) WITHOUT ROWID')
            sizes = {4: 0, 6: 0}
            for family in (4, 6):
                url = base + f'user-country-ipv{family}.csv'
                with urlopen(url, timeout=60) as stream:
                    def ranges():
                        size = 0
                        for line in iter(lambda: stream.readline(512), b''):
                            size += len(line)
                            if len(line) >= 512 or size > 256*1024*1024:
                                raise ValueError('Country database exceeds size limit')
                            start, end, country = next(csv.reader([line.decode('ascii')]))
                            first, last = ip_address(start), ip_address(end)
                            if first.version != family or last.version != family or first > last or not COUNTRY.fullmatch(country):
                                raise ValueError('Invalid country range')
                            sizes[family] += 1
                            yield family, first.packed, last.packed, country
                    db.executemany('INSERT INTO ranges VALUES(?,?,?,?)', ranges())
            if min(sizes.values()) < 10000 or db.execute('PRAGMA quick_check').fetchone() != ('ok',):
                raise ValueError('Incomplete country database')
            db.commit()
        candidate.chmod(0o644)
        os.replace(candidate, path)
        print(f'Installed ip-location-db user-country {month}: {sizes}')


def report():
    with closing(sqlite3.connect('file:/var/lib/isso/comments.db?mode=ro', uri=True)) as db:
        rows = db.execute('SELECT country,views FROM mirror_country_views ORDER BY views DESC,country').fetchall()
    print('Country  Counted views (mirror-wide; ZZ = unknown)')
    for code, count in rows:
        print(f'{code:7}  {count}')
    print('Total since country counting began:', sum(n for _, n in rows))
    print('Country estimates: https://github.com/sapics/ip-location-db')


def post_report(db, posts, slug=None):
    if slug is not None and slug not in posts:
        raise SystemExit('Unknown essay slug: '+slug)
    # Consistent snapshot while the service continues to count views.
    db.execute('BEGIN')
    lifetime = dict(db.execute('SELECT post,views FROM mirror_counts'))
    breakdown = {}
    for post, code, count in db.execute('SELECT post,country,views FROM mirror_post_country_views ORDER BY views DESC,country'):
        breakdown.setdefault(post, {})[code] = count
    print('Essay | Lifetime views | Views since per-post tracking | Country counts')
    for post in sorted([slug] if slug else posts, key=lambda p: (-lifetime.get(p,0),posts[p])):
        counts = breakdown.get(post, {})
        detail = ', '.join(f'{c}: {n}' for c,n in counts.items()) or '—'
        print(f'{posts[post]} | {lifetime.get(post,0)} | {sum(counts.values())} | {detail}')
    print('Per-post countries since 5 November 2026. ZZ = unknown; — = no new counted views.')


if __name__ == '__main__':
    if sys.argv[1:] == ['refresh']:
        refresh()
    elif sys.argv[1:] == ['report']:
        report()
    elif sys.argv[1:2] == ['by-post'] and len(sys.argv) in (2,3):
        posts = json.loads(Path('/opt/humanstories-isso/mirror-posts.json').read_text(encoding='utf-8'))
        with closing(sqlite3.connect('file:/var/lib/isso/comments.db?mode=ro',uri=True)) as db:
            post_report(db, posts, sys.argv[2] if len(sys.argv)==3 else None)
    else:
        sys.exit('Use refresh, report, or by-post [essay-slug].')
