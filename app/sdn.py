"""Parse the OFAC files, load them into Mongo, and hold the in-memory name index."""
import csv
import re
import tempfile
from pathlib import Path
from types import SimpleNamespace
from urllib.request import Request, urlopen
from urllib.parse import urlparse

from app import config

MONTHS = {m: i + 1 for i, m in enumerate(
    ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"])}
SDN_COLS = 12
ALT_COLS = 5

# In-memory index. Screening scans these and never queries Mongo per call.
ENTRIES: dict[int, dict] = {}
NAMES: list[str] = []      # normalized primary names and aliases
NAME_ENTS: list[int] = []  # ent_num for each row of NAMES
OFAC_EXPORTS = "https://sanctionslistservice.ofac.treas.gov/api/PublicationPreview/exports/"
NAMES_BY_ENT: dict[int, list[str]] = {}  # the same names grouped by entry


def _clean(value: str) -> str:
    value = value.strip()
    return "" if value == "-0-" else value


def _parse_date(text: str) -> str | None:
    """'12 Jan 1970' -> '1970-01-12', 'Jan 1970' -> '1970-01', '1970' -> '1970'."""
    text = text.strip().rstrip(".")
    m = re.fullmatch(r"(\d{1,2}) ([A-Za-z]{3}) (\d{4})", text)
    if m and m.group(2).lower() in MONTHS:
        return f"{m.group(3)}-{MONTHS[m.group(2).lower()]:02d}-{int(m.group(1)):02d}"
    m = re.fullmatch(r"([A-Za-z]{3}) (\d{4})", text)
    if m and m.group(1).lower() in MONTHS:
        return f"{m.group(2)}-{MONTHS[m.group(1).lower()]:02d}"
    if re.fullmatch(r"\d{4}", text):
        return text
    return None


def parse_remarks(remarks: str) -> tuple[list[str], list[str]]:
    """Pull every date of birth and nationality out of the free-text Remarks column."""
    dobs: list[str] = []
    nationalities: list[str] = []
    for part in remarks.split(";"):
        part = re.sub(r"^alt\.\s+", "", part.strip().rstrip("."), flags=re.I)
        m = re.match(r"^DOB\s+(?:circa\s+)?(.+)$", part, re.I)
        if m:
            pieces = [_parse_date(p) for p in re.split(r"\s+to\s+", m.group(1))]
            pieces = [p for p in pieces if p]
            if len(pieces) == 2 and all(len(p) == 4 for p in pieces):
                pieces = [str(y) for y in range(int(pieces[0]), int(pieces[1]) + 1)]
            for p in pieces:
                if p not in dobs:
                    dobs.append(p)
            continue
        m = re.match(r"^(?:nationality|citizen)\s+(.+)$", part, re.I)
        if m and m.group(1).strip() not in nationalities:
            nationalities.append(m.group(1).strip())
    return dobs, nationalities


def parse_files(sdn_path: Path = config.SDN_CSV, alt_path: Path = config.ALT_CSV) -> tuple[list[dict], int]:
    """Return (entries, alias_row_count). Neither file has a header row."""
    aliases: dict[int, list[str]] = {}
    alias_rows = 0
    with open(alt_path, newline="", encoding="latin-1") as f:
        for row in csv.reader(f):
            if len(row) < ALT_COLS:  # trailing DOS end-of-file line
                continue
            alias_rows += 1
            name = _clean(row[3])
            if name:
                aliases.setdefault(int(row[0]), []).append(name)

    entries = []
    with open(sdn_path, newline="", encoding="latin-1") as f:
        for row in csv.reader(f):
            if len(row) < SDN_COLS:
                continue
            ent_num = int(row[0])
            remarks = _clean(row[11])
            dobs, nationalities = parse_remarks(remarks)
            entries.append({
                "ent_num": ent_num,
                "name": _clean(row[1]),
                "type": _clean(row[2]).lower() or "entity",
                "program": _clean(row[3]),
                "aliases": aliases.get(ent_num, []),
                "dobs": dobs,
                "nationalities": nationalities,
                "remarks": remarks,
            })
    return entries, alias_rows


def build_index(entries: list[dict], index=None) -> None:
    """Rebuild the in-memory index. Call only when the list is reloaded."""
    from app.screening import normalize

    index = index if index is not None else SimpleNamespace(
        ENTRIES=ENTRIES, NAMES=NAMES, NAME_ENTS=NAME_ENTS, NAMES_BY_ENT=NAMES_BY_ENT)
    index.ENTRIES.clear()
    index.NAMES.clear()
    index.NAME_ENTS.clear()
    index.NAMES_BY_ENT.clear()
    for e in entries:
        index.ENTRIES[e["ent_num"]] = e
        seen = set()
        for name in [e["name"], *e["aliases"]]:
            variants = [name]
            if e["type"] == "individual" and "," in name:
                # 'ROTENBERG, Boris Romanovich' is also screened as 'BORIS ROTENBERG', so a
                # name given without the patronymic still reaches the listed person.
                last, given = name.split(",", 1)
                if len(given.split()) > 1:
                    variants.append(f"{given.split()[0]} {last}")
            for variant in variants:
                norm = normalize(variant)
                if norm and norm not in seen:
                    seen.add(norm)
                    index.NAMES.append(norm)
                    index.NAME_ENTS.append(e["ent_num"])
                    index.NAMES_BY_ENT.setdefault(e["ent_num"], []).append(norm)


def isolated_index(entries):
    """An official download used by a demo must not replace any live index."""
    index = SimpleNamespace(ENTRIES={}, NAMES=[], NAME_ENTS=[], NAMES_BY_ENT={})
    build_index(entries, index)
    return index


def _official_download_url(url, filename):
    """SLS redirects its export endpoint to its exact government S3 bucket."""
    parsed = urlparse(url)
    if parsed.scheme != "https" or parsed.username or parsed.password or parsed.port not in (None, 443):
        return False
    if parsed.hostname == "sanctionslistservice.ofac.treas.gov":
        return parsed.path == "/api/PublicationPreview/exports/" + filename
    return (
        parsed.hostname == "wc2h-sls-prod-public-published.s3.us-gov-west-1.amazonaws.com"
        and parsed.path.startswith("/Published/")
        and parsed.path.rsplit("/", 1)[-1].upper() == filename
    )


def _official_source():
    """Fetch both official exports for the isolated, rules-only batch test."""
    with tempfile.TemporaryDirectory() as tmp:
        paths = []
        for name in ("SDN.CSV", "ALT.CSV"):
            request = Request(OFAC_EXPORTS + name, headers={"User-Agent": "SanctionsScreeningDemo/1.0", "Cache-Control": "no-cache"})
            with urlopen(request, timeout=60) as response:
                data = response.read(25 * 1024 * 1024 + 1)
                if response.status != 200 or not data or len(data) > 25 * 1024 * 1024:
                    raise ValueError("invalid official OFAC download")
                if not _official_download_url(response.url, name):
                    raise ValueError("unexpected download origin")
            path = Path(tmp) / name
            path.write_bytes(data)
            paths.append(path)
        entries, aliases = parse_files(*paths)
    return entries, aliases, "OFAC Sanctions List Service"


def render_entry(e: dict) -> str:
    """The text an 'sdn' citation is checked against."""
    lines = [
        f"SDN entry {e['ent_num']}: {e['name']}",
        f"Type: {e['type']}",
        f"Program: {e['program']}",
    ]
    if e["aliases"]:
        lines.append("Also known as: " + "; ".join(e["aliases"]))
    if e["dobs"]:
        lines.append("Date of birth: " + "; ".join(e["dobs"]))
    if e["nationalities"]:
        lines.append("Nationality: " + "; ".join(e["nationalities"]))
    if e["remarks"]:
        lines.append("Remarks: " + e["remarks"])
    return "\n".join(lines)


def _archil_disk(create: bool = False):
    import archil

    archil.configure(api_key=config.ARCHIL_API_KEY, region=config.ARCHIL_REGION, timeout=30.0)
    disks = archil.list_disks(name=config.ARCHIL_DISK)
    if disks:
        return disks[0]
    if not create:
        raise LookupError(f"no Archil disk named {config.ARCHIL_DISK}")
    return archil.create_disk(name=config.ARCHIL_DISK).disk


def upload() -> list[str]:
    """Store sdn.csv, alt.csv and everything in Data/ on the Archil disk."""
    disk = _archil_disk(create=True)
    files = {"sdn.csv": config.SDN_CSV, "alt.csv": config.ALT_CSV}
    files.update({f"Data/{p.name}": p for p in sorted(config.DATA_DIR.iterdir())
                  if p.is_file() and not p.name.startswith(".")})
    for key, path in files.items():
        disk.put_object(key, path.read_bytes())
    return list(files)


def fetch_from_archil(dest: Path) -> tuple[Path, Path]:
    """Download the two OFAC files from the Archil disk into dest."""
    disk = _archil_disk()
    paths = []
    for key in ("sdn.csv", "alt.csv"):
        data = disk.get_object(key)
        if not data:
            raise ValueError(f"{key} is empty on the Archil disk")
        (dest / key).write_bytes(data)
        paths.append(dest / key)
    return paths[0], paths[1]


def parse_source() -> tuple[list[dict], int, str]:
    """Parse the OFAC files from the Archil disk. After two failures, use the local files."""
    if config.ARCHIL_API_KEY:
        for attempt in (1, 2):
            try:
                with tempfile.TemporaryDirectory() as tmp:
                    entries, alias_rows = parse_files(*fetch_from_archil(Path(tmp)))
                if not entries:
                    raise ValueError("no rows parsed")
                return entries, alias_rows, f"archil:{config.ARCHIL_DISK}"
            except Exception as exc:
                print(f"Archil load failed (attempt {attempt} of 2): {type(exc).__name__}", flush=True)
    entries, alias_rows = parse_files()
    return entries, alias_rows, "local files"


def load() -> dict:
    """Parse the CSVs, replace sdn_entries in Mongo, rebuild the index, return counts."""
    from app import db

    entries, alias_rows, source = parse_source()
    coll = db.sdn_entries()
    coll.delete_many({})
    coll.insert_many(entries)
    for e in entries:
        e.pop("_id", None)
    db.ensure_indexes()
    try:
        db.ensure_search_index()
    except Exception as exc:  # screening falls back to the in-memory scan
        print(f"Atlas Search index not created: {type(exc).__name__}", flush=True)
    build_index(entries)
    individuals = [e for e in entries if e["type"] == "individual"]
    return {
        "source": source,
        "rows": len(entries),
        "individuals": len(individuals),
        "individuals_with_dob": sum(1 for e in individuals if e["dobs"]),
        "alias_rows": alias_rows,
        "in_mongo": coll.count_documents({}),
    }


def ensure_index() -> None:
    """At startup: build the index from Mongo, the system of record."""
    if ENTRIES:
        return
    from app import db

    entries = list(db.sdn_entries().find({}, {"_id": 0}))
    if not entries:
        raise RuntimeError("sdn_entries is empty. Run: python -m app.sdn")
    build_index(entries)


if __name__ == "__main__":
    import sys

    if sys.argv[1:] == ["upload"]:
        print(f"stored on Archil disk {config.ARCHIL_DISK}:", ", ".join(upload()))
    else:
        for key, value in load().items():
            print(f"{key}: {value}")
