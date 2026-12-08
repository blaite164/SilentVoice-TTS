"""
core/checksums.py — Перевірка контрольних сум SHA-256 для завантажуваних рантаймів та файлів.
"""

from __future__ import annotations

import hashlib
import re
import threading
from pathlib import Path
from typing import Any, Dict, Optional

from core.lazy_import import lazy_module

requests = lazy_module("requests")

_SHA256_HEX_RE = re.compile(r"\b([a-fA-F0-9]{64})\b")
_URL_SHA256_LOCK = threading.Lock()
_URL_SHA256_REGISTRY: Dict[str, str] = {}


def normalize_sha256(raw: str) -> str:
    text = str(raw or "").strip().lower()
    if text.startswith("sha256:"):
        text = text.split(":", 1)[1].strip()
    return text if _SHA256_HEX_RE.fullmatch(text) else ""


def extract_github_asset_sha256(asset: Dict[str, Any]) -> str:
    if not isinstance(asset, dict):
        return ""
    return normalize_sha256(str(asset.get("digest", "") or ""))


def parse_sha256sums_text(blob: str) -> Dict[str, str]:
    """Розбирає вміст SHA256SUMS.txt у словник {lowercase_filename: sha256}."""
    out: Dict[str, str] = {}
    for raw_line in str(blob or "").splitlines():
        line = raw_line.strip()
        if not line:
            continue
        m = _SHA256_HEX_RE.search(line)
        if not m:
            continue
        digest = m.group(1).lower()
        rest = line[m.end() :].strip().lstrip("*").strip()
        if rest:
            fname = Path(rest).name.lower()
            if fname:
                out[fname] = digest
    return out


def register_url_sha256(url: str, sha256: str) -> None:
    clean_url = str(url or "").strip()
    norm = normalize_sha256(sha256)
    if not clean_url or not norm:
        return
    with _URL_SHA256_LOCK:
        _URL_SHA256_REGISTRY[clean_url] = norm


def get_registered_url_sha256(url: str) -> str:
    clean_url = str(url or "").strip()
    if not clean_url:
        return ""
    with _URL_SHA256_LOCK:
        return _URL_SHA256_REGISTRY.get(clean_url, "")


def register_release_asset_hashes(
    release: Dict[str, Any],
    *,
    proxies: Optional[Dict[str, str]] = None,
    timeout: float = 8.0,
) -> None:
    """Реєструє SHA-256 з поля `digest` асетів GitHub Release та (за наявності) з `SHA256SUMS.txt`."""
    if not isinstance(release, dict):
        return
    assets = release.get("assets", []) or []
    missing_digest_assets: list[tuple[str, str]] = []
    sums_url = ""

    for asset in assets:
        if not isinstance(asset, dict):
            continue
        name = str(asset.get("name", "") or "").strip()
        url = str(asset.get("browser_download_url", "") or "").strip()
        if not name or not url:
            continue
        low_name = name.lower()
        if low_name in ("sha256sums.txt", "checksums.txt") or low_name.endswith(".sha256"):
            if not sums_url:
                sums_url = url
            continue
        digest = extract_github_asset_sha256(asset)
        if digest:
            register_url_sha256(url, digest)
        else:
            missing_digest_assets.append((low_name, url))

    if missing_digest_assets and sums_url:
        try:
            resp = requests.get(sums_url, proxies=proxies, timeout=timeout)
            if resp.status_code == 200 and resp.text:
                parsed = parse_sha256sums_text(resp.text)
                for low_name, url in missing_digest_assets:
                    if low_name in parsed:
                        register_url_sha256(url, parsed[low_name])
        except Exception:
            pass


def compute_file_sha256(path: Path, chunk_size: int = 1024 * 1024) -> str:
    hasher = hashlib.sha256()
    with open(path, "rb") as fh:
        while True:
            chunk = fh.read(chunk_size)
            if not chunk:
                break
            hasher.update(chunk)
    return hasher.hexdigest().lower()


def verify_file_sha256(
    path: Path,
    expected_sha256: str,
    label: str = "",
    *,
    unlink_on_error: bool = False,
) -> None:
    expected = normalize_sha256(expected_sha256)
    if not expected:
        return
    actual = compute_file_sha256(path)
    if actual != expected:
        if unlink_on_error:
            try:
                path.unlink(missing_ok=True)
            except OSError:
                pass
        name = label or path.name
        raise RuntimeError(
            f"SHA-256 verification failed for {name}: expected {expected[:12]}..., got {actual[:12]}..."
        )
