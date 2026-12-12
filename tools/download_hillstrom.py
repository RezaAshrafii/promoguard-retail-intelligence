"""Download the public Hillstrom challenge CSV without adding it to Git."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import tempfile
from datetime import UTC, datetime
from pathlib import Path
from urllib.request import Request, urlopen

from promoguard.experiments.hillstrom import HILLSTROM_DOWNLOAD_URL


def download(output: Path) -> dict[str, str | int]:
    """Fetch the publisher-linked CSV using an atomic local write."""
    output = output.resolve()
    metadata_path = output.with_suffix(output.suffix + ".metadata.json")
    if output.exists() or metadata_path.exists():
        raise FileExistsError(f"Refusing to overwrite existing dataset or provenance: {output}")
    output.parent.mkdir(parents=True, exist_ok=True)
    digest = hashlib.sha256()
    byte_count = 0
    request = Request(HILLSTROM_DOWNLOAD_URL, headers={"User-Agent": "PromoGuard public benchmark research"})
    temporary_path: Path | None = None
    try:
        with urlopen(request, timeout=60) as response:
            if response.status != 200:
                raise OSError(f"Publisher returned HTTP {response.status}")
            with tempfile.NamedTemporaryFile(
                mode="wb", prefix=f"{output.name}.", suffix=".part", dir=output.parent, delete=False
            ) as temporary:
                temporary_path = Path(temporary.name)
                while chunk := response.read(1024 * 1024):
                    temporary.write(chunk)
                    digest.update(chunk)
                    byte_count += len(chunk)
        if byte_count == 0:
            raise OSError("Publisher returned an empty file")
        if output.exists():
            raise FileExistsError(f"Refusing to overwrite existing file: {output}")
        source_hash = digest.hexdigest()
        metadata = {
            "schema_version": "1.0.0",
            "dataset": "Hillstrom Email Analytics challenge",
            "source_url": HILLSTROM_DOWNLOAD_URL,
            "source_version": "publisher-linked challenge CSV; upstream version not declared",
            "retrieved_at_utc": datetime.now(UTC).isoformat(),
            "bytes": byte_count,
            "sha256": source_hash,
            "license_status": "review_required_before_external_or_commercial_use",
            "download_method": "publisher-linked HTTPS response; atomic local write",
        }
        metadata_temporary: Path | None = None
        try:
            with tempfile.NamedTemporaryFile(
                mode="w", encoding="utf-8", prefix=f"{metadata_path.name}.",
                suffix=".part", dir=output.parent, delete=False,
            ) as temporary:
                metadata_temporary = Path(temporary.name)
                json.dump(metadata, temporary, indent=2)
                temporary.write("\n")
            if output.exists() or metadata_path.exists():
                raise FileExistsError(f"Refusing to overwrite existing dataset or provenance: {output}")
            os.replace(temporary_path, output)
            os.replace(metadata_temporary, metadata_path)
        finally:
            if metadata_temporary is not None:
                metadata_temporary.unlink(missing_ok=True)
        return {"path": str(output), "bytes": byte_count, "sha256": source_hash}
    finally:
        if temporary_path is not None:
            temporary_path.unlink(missing_ok=True)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--output",
        type=Path,
        default=Path("data/raw/hillstrom/hillstrom-email-analytics-2008.csv"),
    )
    arguments = parser.parse_args()
    print(json.dumps(download(arguments.output), indent=2))


if __name__ == "__main__":
    main()
