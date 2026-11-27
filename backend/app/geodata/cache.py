import hashlib
import json
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path
from tempfile import NamedTemporaryFile
from urllib.request import Request, urlopen


@dataclass(frozen=True)
class Download:
    url: str
    size_bytes: int
    sha256: str
    downloaded_at: str


def write_json(path: Path, data: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(dir=path.parent, delete=False) as temp:
        temporary_path = Path(temp.name)
    try:
        temporary_path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        temporary_path.replace(path)
    finally:
        temporary_path.unlink(missing_ok=True)


def _check_cached(path: Path, record_path: Path, url: str, size: int, sha256: str) -> Download | None:
    try:
        record = Download(**json.loads(record_path.read_bytes()))
        if record.url != url or record.size_bytes != size or path.stat().st_size != size:
            return None
        datetime.fromisoformat(record.downloaded_at)
        with path.open("rb") as stream:
            actual_hash = hashlib.file_digest(stream, "sha256").hexdigest()
        return record if actual_hash == record.sha256 == sha256 else None
    except (OSError, ValueError, TypeError):
        return None


def fetch(url: str, path: Path, *, size: int, sha256: str) -> Download:
    """Cache a pinned public dataset only after its payload passes validation."""
    record_path = path.with_name(path.name + ".download.json")
    cached = _check_cached(path, record_path, url, size, sha256)
    if cached:
        return cached

    path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(dir=path.parent, delete=False) as temp:
        temporary_path = Path(temp.name)
    try:
        request = Request(url, headers={"User-Agent": "WHICH-WAY/0.1 geodata preparation"})
        downloaded = 0
        checksum = hashlib.sha256()
        with urlopen(request, timeout=45) as response, temporary_path.open("wb") as stream:
            while chunk := response.read(1024 * 1024):
                downloaded += len(chunk)
                if downloaded > size:
                    raise ValueError(f"Unexpected byte count for {url}")
                stream.write(chunk)
                checksum.update(chunk)
        digest = checksum.hexdigest()
        if downloaded != size or digest != sha256:
            raise ValueError(f"Download failed size or SHA-256 verification for {url}")
        record = Download(url, downloaded, digest, datetime.now(UTC).isoformat())
        temporary_path.replace(path)
        write_json(record_path, asdict(record))
        return record
    finally:
        temporary_path.unlink(missing_ok=True)
