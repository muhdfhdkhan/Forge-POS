"""Restaurant logo storage and validation helpers.

The Settings page lets the owner pick any PNG/JPG image from disk. That file is
validated and copied into ForgePOS's own data folder so the logo keeps working
even if the original file is moved, and so the path stored in settings stays
short and stable. The same helpers are used by the header, receipt preview and
thermal-printer raster code.
"""

from __future__ import annotations

import shutil
from pathlib import Path

from forgepos.config import paths
from forgepos.core.errors import ForgeError

LOGO_EXTENSIONS: frozenset[str] = frozenset({".png", ".jpg", ".jpeg", ".bmp", ".gif"})
MAX_LOGO_BYTES = 5 * 1024 * 1024  # 5 MB is plenty for a receipt logo
LOGO_STORE_DIR_NAME = "branding"
LOGO_FILE_STEM = "restaurant_logo"


def logo_dir() -> Path:
    """Return the folder that keeps the app's copy of the restaurant logo."""
    folder = paths.data_dir() / LOGO_STORE_DIR_NAME
    folder.mkdir(parents=True, exist_ok=True)
    return folder


def validate_logo_file(path: str | Path) -> Path:
    """Return ``path`` as a Path when it is an existing, readable image."""
    text = str(path or "").strip()
    if not text:
        raise ForgeError("Choose a PNG or JPG image for the restaurant logo.")
    source = Path(text).expanduser()
    if not source.is_file():
        raise ForgeError(
            "Logo image file was not found. Choose a PNG or JPG image from this computer."
        )
    if source.suffix.lower() not in LOGO_EXTENSIONS:
        raise ForgeError("Logo must be a PNG, JPG, BMP or GIF image.")
    try:
        size = source.stat().st_size
    except OSError as exc:
        raise ForgeError(f"Could not read the logo image: {exc}") from exc
    if size <= 0:
        raise ForgeError("The selected logo image is empty.")
    if size > MAX_LOGO_BYTES:
        raise ForgeError("Logo image is too large (maximum 5 MB).")
    try:
        from PIL import Image
    except ImportError as exc:  # pragma: no cover - Pillow is a runtime dependency
        raise ForgeError(
            "Image support is unavailable. Reinstall ForgePOS to enable logo uploads."
        ) from exc
    try:
        with Image.open(source) as image:
            image.verify()
    except Exception as exc:
        raise ForgeError(
            "That file is not a valid image. Choose a PNG or JPG logo."
        ) from exc
    return source


def store_logo(source: str | Path) -> str:
    """Validate ``source`` and copy it into the ForgePOS data folder.

    Returns the stored path as a string suitable for the ``restaurant_logo``
    setting. Re-selecting the already stored file keeps it in place.
    """
    validated = validate_logo_file(source)
    dest_dir = logo_dir()
    extension = validated.suffix.lower()
    dest = dest_dir / f"{LOGO_FILE_STEM}{extension}"
    try:
        same_file = validated.resolve() == dest.resolve()
    except OSError:  # pragma: no cover - defensive path resolution fallback
        same_file = False
    if not same_file:
        temp = dest.with_name(dest.name + ".tmp")
        try:
            shutil.copy2(validated, temp)
            temp.replace(dest)
        except OSError as exc:
            try:
                temp.unlink(missing_ok=True)
            except OSError:
                pass
            raise ForgeError(f"Could not save the logo image: {exc}") from exc
        # Only remove the previous copy after the new image is safely in place.
        for old in dest_dir.glob(f"{LOGO_FILE_STEM}.*"):
            if old.suffix.lower() != extension:
                try:
                    old.unlink()
                except OSError:
                    pass
    return str(dest)


def clear_stored_logos() -> None:
    """Remove the app's copied logo files (used when the logo field is cleared)."""
    try:
        directory = logo_dir()
    except OSError:
        return
    for old in directory.glob(f"{LOGO_FILE_STEM}.*"):
        try:
            old.unlink()
        except OSError:
            pass


def stored_logo_path(value: str | dict[str, str] | None) -> Path | None:
    """Return the configured logo path when the file exists, without validating it."""
    if isinstance(value, dict):
        raw = value.get("restaurant_logo", "")
    else:
        raw = value
    text = str(raw or "").strip()
    if not text:
        return None
    path = Path(text).expanduser()
    if not path.is_file() or path.suffix.lower() not in LOGO_EXTENSIONS:
        return None
    return path


def resolve_logo(value: str | dict[str, str] | None) -> Path | None:
    """Return a valid, existing logo path or None when unset/missing/corrupt."""
    path = stored_logo_path(value)
    if path is None:
        return None
    try:
        return validate_logo_file(path)
    except ForgeError:
        return None


__all__ = [
    "LOGO_EXTENSIONS",
    "LOGO_FILE_STEM",
    "clear_stored_logos",
    "logo_dir",
    "resolve_logo",
    "store_logo",
    "stored_logo_path",
    "validate_logo_file",
]
