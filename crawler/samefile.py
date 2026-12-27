"""One file, many addresses: the parts of a site's PDF addresses that never change the file (a view counter, a session or
version code), learned from the fingerprints (content_sha) of what the brand already has.

Prod 2026-12-27: Mammoth and Nortek had 21,174 addresses for 3,091 files, a new `lgt` code on every page view. The code
can't just be dropped: Nordyne's and American Standard's sites give no PDF without it."""
from urllib.parse import urlsplit

MIN_FILES = 5  # files seen under two or more codes before a part is trusted
MIN_SAME = 0.99  # prod: 100% for lgt, display, refresh, sfvrsn; 98% and less for parts that can choose the file
MAX_PARTS = 12  # different part names on one site; past this the addresses are searches or forms, not codes


def _split(url):
    """(site, address before the ?, its parts in order), or None for an address that can't be read."""
    try:
        parts = urlsplit(url)
        host = (parts.hostname or "").lower()
    except ValueError:
        return None
    return host, f"{host}{parts.path}", tuple(sorted(p for p in parts.query.split("&") if p))


def _without(parts, names):
    return tuple(p for p in parts if p.split("=", 1)[0] not in names)


def learn(files):
    """{site: {part names that never change the file}} from [(address, fingerprint)]."""
    sites = {}
    for url, sha in files:
        split = _split(url)
        if split:
            sites.setdefault(split[0], []).append((split[1], split[2], sha))
    codes = {}
    for host, rows in sites.items():
        names = {p.split("=", 1)[0] for _, parts, _ in rows for p in parts}
        if not names or len(names) > MAX_PARTS:
            continue
        for name in names:
            groups = {}
            for base, parts, sha in rows:
                groups.setdefault((base, _without(parts, {name})), []).append(sha)
            several = [shas for shas in groups.values() if len(shas) > 1]
            same = sum(1 for shas in several if len(set(shas)) == 1)
            if len(several) >= MIN_FILES and same >= MIN_SAME * len(several):
                codes.setdefault(host, set()).add(name)
    return codes


def file_key(url, codes):
    """What stays the same for one file whatever its code; None on a site with no learned codes."""
    if not codes:
        return None
    split = _split(url)
    if split is None or split[0] not in codes:
        return None
    return split[1], _without(split[2], codes[split[0]])
