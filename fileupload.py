import os
import sys
import json
import tempfile
from pathlib import Path
from typing import Dict, Any, List, Optional, Tuple
from datetime import datetime

from dotenv import load_dotenv
from PIL import Image, ImageOps

import cloudinary
import cloudinary.uploader
import re
import unicodedata



# =========================
# HARD-CODE YOUR SETTINGS
# =========================

INPUT_DIR = Path("./files")
DIR_UPLOADED_JSON = Path("./uploaded_report")
CLOUDINARY_FOLDER = "video"  # or None

# WebP settings (applied only to image files)
WEBP_QUALITY = 80
HD_MAX_SIDE = 1920
LOSSLESS_IF_ALPHA = True

# Upload settings
OVERWRITE_EXISTING = False

# ---- Limits & Large upload behavior ----
MAX_FILE_SIZE = 100 * 1024 * 1024          # 100 MB hard limit (skip if bigger)
LARGE_UPLOAD_THRESHOLD = 20 * 1024 * 1024  # use upload_large() above this size
LARGE_CHUNK_SIZE = 6 * 1024 * 1024         # 6 MB chunks (safe default)

# Only these extensions get converted to WebP; everything else uploads as-is.
IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".bmp", ".tif", ".tiff", ".gif", ".webp"}

IGNORE_DIR_NAMES = {DIR_UPLOADED_JSON.name, ".git", "node_modules"}


def has_alpha(img: Image.Image) -> bool:
    if img.mode in ("RGBA", "LA"):
        return True
    if img.mode == "P" and "transparency" in img.info:
        return True
    return False

_slug_keep = re.compile(r"[^A-Za-z0-9_-]+")  # everything else -> '-'
_dash_collapse = re.compile(r"-{2,}")

def _slugify_segment(seg: str) -> str:
    seg = unicodedata.normalize("NFKC", seg)
    seg = re.sub(r"\s+", "-", seg)          # whitespace -> '-'
    seg = _slug_keep.sub("-", seg)          # unusual chars -> '-'
    seg = _dash_collapse.sub("-", seg)      # collapse dashes
    seg = seg.strip("-")                   # trim dashes
    return seg or "file"

def safe_rel_posix_sanitized(input_dir: Path, file_path: Path) -> str:
    rel = file_path.relative_to(input_dir)
    parts = [_slugify_segment(p) for p in rel.parts]
    return "/".join(parts)

def safe_rel_no_ext_posix_sanitized(input_dir: Path, file_path: Path) -> str:
    rel_no_ext = file_path.relative_to(input_dir).with_suffix("")
    parts = [_slugify_segment(p) for p in rel_no_ext.parts]
    return "/".join(parts)



def safe_rel_posix(input_dir: Path, file_path: Path) -> str:
    # sanitized relative path for reporting/logging
    return safe_rel_posix_sanitized(input_dir, file_path)

def safe_public_id(input_dir: Path, file_path: Path) -> str:
    """
    Deterministic sanitized public_id that avoids collisions between same-name files of different types.
    Example: "docs/file.pdf" -> "docs/file__pdf"
    """
    rel_no_ext = safe_rel_no_ext_posix_sanitized(input_dir, file_path)
    ext = _slugify_segment(file_path.suffix.lower().lstrip(".")) or "noext"
    return f"{rel_no_ext}__{ext}"



def configure_cloudinary() -> None:
    env_path = Path(__file__).resolve().parent / ".env"
    load_dotenv(dotenv_path=env_path, override=True)

    cloudinary_url = os.environ.get("CLOUDINARY_URL")
    if cloudinary_url:
        cloudinary.config(cloudinary_url=cloudinary_url)
        return

    cloud_name = os.environ.get("CLOUDINARY_CLOUD_NAME")
    api_key = os.environ.get("CLOUDINARY_API_KEY")
    api_secret = os.environ.get("CLOUDINARY_API_SECRET")

    if not (cloud_name and api_key and api_secret):
        raise RuntimeError(
            f"Missing Cloudinary credentials. Checked .env at: {env_path} "
            "Set CLOUDINARY_URL or CLOUDINARY_CLOUD_NAME/CLOUDINARY_API_KEY/CLOUDINARY_API_SECRET."
        )

    cloudinary.config(
        cloud_name=cloud_name,
        api_key=api_key,
        api_secret=api_secret,
        secure=True,
    )


def make_webp(
    src_path: Path,
    dst_path: Path,
    *,
    quality: int,
    hd_max_side: int,
    lossless_if_alpha: bool,
) -> Tuple[Path, Dict[str, Any]]:
    meta: Dict[str, Any] = {"source": str(src_path), "hd_max_side": hd_max_side}

    with Image.open(src_path) as img:
        img = ImageOps.exif_transpose(img)

        n_frames = getattr(img, "n_frames", 1)
        if n_frames and n_frames > 1:
            meta["note"] = f"Animated image detected ({n_frames} frames). Converted first frame only."
            try:
                img.seek(0)
            except Exception:
                pass

        w0, h0 = img.size
        meta["original_size"] = [w0, h0]

        if max(w0, h0) > hd_max_side:
            img.thumbnail((hd_max_side, hd_max_side), Image.Resampling.LANCZOS)
            meta["resized_to_hd"] = True
            meta["new_size"] = list(img.size)
        else:
            meta["resized_to_hd"] = False
            meta["new_size"] = [w0, h0]

        alpha = has_alpha(img)
        meta["alpha"] = alpha

        if alpha:
            if img.mode not in ("RGBA", "LA"):
                img = img.convert("RGBA")
            save_kwargs = {
                "format": "WEBP",
                "lossless": bool(lossless_if_alpha),
                "quality": quality if not lossless_if_alpha else 100,
                "method": 6,
            }
        else:
            if img.mode != "RGB":
                img = img.convert("RGB")
            save_kwargs = {
                "format": "WEBP",
                "lossless": False,
                "quality": quality,
                "method": 6,
            }

        dst_path.parent.mkdir(parents=True, exist_ok=True)
        img.save(dst_path, **save_kwargs)

    meta["webp_path"] = str(dst_path)
    meta["webp_bytes"] = dst_path.stat().st_size
    return dst_path, meta


def upload_any_to_cloudinary(
    file_path: Path,
    *,
    public_id: str,
    folder: Optional[str],
    overwrite: bool,
    resource_type: str = "auto",
) -> Dict[str, Any]:
    """
    Upload ANY file type (pdf/video/image/raw/etc).
    Enforces MAX_FILE_SIZE and uses upload_large above LARGE_UPLOAD_THRESHOLD.
    """
    size = file_path.stat().st_size
    if size > MAX_FILE_SIZE:
        raise ValueError(f"File exceeds 100MB limit: {size} bytes > {MAX_FILE_SIZE} bytes")

    options: Dict[str, Any] = {
        "resource_type": resource_type,   # key: "auto" accepts pdf/video/raw/etc
        "public_id": public_id,
        "overwrite": overwrite,
        "unique_filename": False,
        "use_filename": False,
    }
    if folder:
        options["folder"] = folder

    if size >= LARGE_UPLOAD_THRESHOLD:
        res = cloudinary.uploader.upload_large(
            str(file_path),
            chunk_size=LARGE_CHUNK_SIZE,
            **options,
        )
    else:
        res = cloudinary.uploader.upload(str(file_path), **options)

    return {
        "public_id": res.get("public_id"),
        "secure_url": res.get("secure_url"),
        "bytes": res.get("bytes"),
        "format": res.get("format"),
        "resource_type": res.get("resource_type"),
        "original_filename": res.get("original_filename"),
        "width": res.get("width"),
        "height": res.get("height"),
    }


def iter_all_files(input_dir: Path) -> List[Path]:
    files: List[Path] = []
    for p in input_dir.rglob("*"):
        if not p.is_file():
            continue
        if p.name.startswith("."):
            continue
        if any(part in IGNORE_DIR_NAMES for part in p.parts):
            continue
        files.append(p)
    return sorted(files)


def is_image_file(path: Path) -> bool:
    return path.suffix.lower() in IMAGE_EXTS


def main() -> int:
    input_dir = INPUT_DIR.expanduser().resolve()
    if not input_dir.exists() or not input_dir.is_dir():
        print(f"ERROR: input folder not found: {input_dir}", file=sys.stderr)
        return 2

    try:
        configure_cloudinary()
    except Exception as e:
        print(f"ERROR: {e}", file=sys.stderr)
        return 3

    files = iter_all_files(input_dir)
    if not files:
        print(f"No files found in: {input_dir}")
        return 0

    results: List[Dict[str, Any]] = []

    with tempfile.TemporaryDirectory(prefix="tmp_upload_") as tmpdir:
        tmpdir_path = Path(tmpdir)

        for src in files:
            rel_path = safe_rel_posix(input_dir, src)
            public_id = safe_public_id(input_dir, src)

            try:
                meta: Dict[str, Any] = {
                    "source": str(src),
                    "relative_path": rel_path,
                    "original_ext": src.suffix.lower(),
                    "original_bytes": src.stat().st_size,
                }

                # Images -> webp -> upload as image
                if is_image_file(src):
                    dst_webp = tmpdir_path / (public_id + ".webp")
                    _, webp_meta = make_webp(
                        src,
                        dst_webp,
                        quality=WEBP_QUALITY,
                        hd_max_side=HD_MAX_SIDE,
                        lossless_if_alpha=LOSSLESS_IF_ALPHA,
                    )
                    meta["image_processing"] = webp_meta

                    upload_info = upload_any_to_cloudinary(
                        dst_webp,
                        public_id=public_id,
                        folder=CLOUDINARY_FOLDER,
                        overwrite=OVERWRITE_EXISTING,
                        resource_type="image",
                    )
                else:
                    # Any non-image (pdf/video/etc) -> upload original as-is, auto-detect type
                    upload_info = upload_any_to_cloudinary(
                        src,
                        public_id=public_id,
                        folder=CLOUDINARY_FOLDER,
                        overwrite=OVERWRITE_EXISTING,
                        resource_type="auto",
                    )

                results.append(
                    {
                        "source": str(src),
                        "relative_path": rel_path,
                        "public_id": upload_info.get("public_id"),
                        "url": upload_info.get("secure_url"),
                        "bytes": upload_info.get("bytes"),
                        "format": upload_info.get("format"),
                        "resource_type": upload_info.get("resource_type"),
                        "width": upload_info.get("width"),
                        "height": upload_info.get("height"),
                        "original_filename": upload_info.get("original_filename"),
                        "meta": meta,
                    }
                )

                print(f"OK  {rel_path} -> {upload_info.get('public_id')} [{upload_info.get('resource_type')}]")

            except Exception as e:
                print(f"FAIL {rel_path} :: {e}", file=sys.stderr)
                results.append({"source": str(src), "relative_path": rel_path, "error": str(e)})

    # Write JSON outputs
    dir_uploaded_json = DIR_UPLOADED_JSON.expanduser().resolve()
    dir_uploaded_json.mkdir(parents=True, exist_ok=True)

    ts = datetime.now().strftime("%Y-%m-%d_%H-%M-%S")
    simple_path = dir_uploaded_json / Path(f"uploaded_files_report_{ts}.json")
    manifest_path = dir_uploaded_json / Path(f"upload_manifest_report_{ts}.json")

    manifest_path.write_text(json.dumps(results, indent=2, ensure_ascii=False), encoding="utf-8")

    simple_list = [
        {"public_id": r.get("public_id"), "url": r.get("url"), "resource_type": r.get("resource_type")}
        for r in results
        if r.get("url")
    ]
    simple_path.write_text(json.dumps(simple_list, indent=2, ensure_ascii=False), encoding="utf-8")

    print("\n=== Saved JSON files ===")
    print(f"- {simple_path}")
    print(f"- {manifest_path}")

    print("\n=== Uploaded files (public_id + url) ===")
    print(json.dumps(simple_list, indent=2, ensure_ascii=False))

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
