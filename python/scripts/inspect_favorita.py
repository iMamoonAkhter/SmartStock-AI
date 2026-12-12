"""Read only the ZIP directory and bounded CSV samples; never extract or import."""

import argparse
import csv
import hashlib
import io
import json
import sys
from pathlib import Path
from types import SimpleNamespace
from zipfile import BadZipFile, ZipFile


def inspect_archive(path: Path) -> dict:
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(chunk)
    result = {"archive": path.name, "bytes": path.stat().st_size,
              "sha256": digest.hexdigest(), "members": []}
    with ZipFile(path) as archive:
        if len(archive.infolist()) > 100:
            raise ValueError("Unexpected archive structure.")
        for member in archive.infolist():
            record = {"name": member.filename, "bytes": member.file_size,
                      "compressed_bytes": member.compress_size}
            if member.filename.endswith(".csv"):
                # Read at most 64 KiB per member, even for a malformed CSV/header.
                # ZIP members are never used as destination filesystem paths.
                with archive.open(member) as source:
                    sample = source.read(65536).decode("utf-8-sig")
                reader = csv.reader(io.StringIO(sample, newline=""), strict=True)
                record["columns"] = next(reader, [])
                record["sample_rows"] = [row for _, row in zip(range(2), reader, strict=False)]
            result["members"].append(record)
    return result


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", nargs="?", type=Path)
    parser.add_argument("--stage", action="store_true", help="Audit and cache the bounded development subset; no training or database writes.")
    arguments = parser.parse_args()
    root = Path(__file__).resolve().parents[2]
    path = arguments.archive
    if path is None:
        candidates = [root / "store-sales-time-series-forecasting.zip",
                      root.parent / "store-sales-time-series-forecasting.zip"]
        path = next((candidate for candidate in candidates if candidate.is_file()), None)
    if path is None or not path.is_file():
        print("Favorita ZIP not found; supply its existing path. No files changed.")
        return 1
    try:
        result = inspect_archive(path)
        if arguments.stage:
            sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
            from app.ml.data import describe, load_favorita

            result["development_subset"] = describe(load_favorita(SimpleNamespace(ml_favorita_path=path)))
    except (OSError, BadZipFile, UnicodeError, csv.Error, ValueError):
        print("Could not inspect or stage the archive safely. The source archive and business data were not changed.")
        return 1
    print(json.dumps(result, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
