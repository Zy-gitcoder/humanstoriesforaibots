"""Offline country lookup and private mirror-wide totals. No visitor address is stored."""
from contextlib import closing
import csv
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


if __name__ == '__main__':
    if sys.argv[1:] == ['refresh']:
        refresh()
    elif sys.argv[1:] == ['report']:
        report()
    else:
        sys.exit('Use refresh or report.')
