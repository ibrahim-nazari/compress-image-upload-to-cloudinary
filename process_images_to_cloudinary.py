import os
import sys
import json
import tempfile
from pathlib import Path
from typing import Dict, Any, List, Optional, Tuple
from datetime import datetime
import re
import unicodedata


from dotenv import load_dotenv
from PIL import Image, ImageOps

import cloudinary
import cloudinary.uploader


# =========================
# HARD-CODE YOUR SETTINGS
# =========================

# Change this to your images folder.
# Windows: Path(r"C:\Users\You\Pictures\images")
# macOS/Linux: Path("/Users/you/Pictures/images")
INPUT_DIR = Path("./images")
DIR_UPLOADED_JSON = Path("./uploaded_report")

# Optional Cloudinary folder (uploads will be under this folder in Cloudinary)
CLOUDINARY_FOLDER = "Drucksachen"  # or None

# WebP settings
WEBP_QUALITY = 80        # typical: 70-85
HD_MAX_SIDE = 1920       # if longest side > this, downscale to this
LOSSLESS_IF_ALPHA = True # recommended for logos/icons with transparency

# Upload settings
OVERWRITE_EXISTING = False

# Output JSON files (saved inside INPUT_DIR)
SIMPLE_LIST_JSON_NAME = "uploaded_files.json"
MANIFEST_JSON_NAME = "upload_manifest.json"


SUPPORTED_EXTS = {".jpg",".webp", ".jpeg", ".png", ".bmp", ".tif", ".tiff", ".gif"}


def has_alpha(img: Image.Image) -> bool:
    if img.mode in ("RGBA", "LA"):
        return True
    if img.mode == "P" and "transparency" in img.info:
        return True
    return False


_slug_keep = re.compile(r"[^A-Za-z0-9_-]+")   # everything else -> '-'
_dash_collapse = re.compile(r"-{2,}")

def _slugify_segment(seg: str) -> str:
    # Normalize unicode (keeps e.g. “ä” as a single codepoint; we just treat it as “unusual” below)
    seg = unicodedata.normalize("NFKC", seg)

    # Convert whitespace (including tabs etc.) to dash
    seg = re.sub(r"\s+", "-", seg)

    # Replace all non [A-Za-z0-9_-] with dash
    seg = _slug_keep.sub("-", seg)

    # Collapse multiple dashes and trim
    seg = _dash_collapse.sub("-", seg).strip("-")

    # Avoid empty segment names (can happen if filename is only symbols)
    return seg or "file"

def safe_rel_no_ext(input_dir: Path, file_path: Path) -> str:
    rel = file_path.relative_to(input_dir).with_suffix("")  # remove extension

    # Build a public_id-like path, but sanitize each segment
    parts = [_slugify_segment(p) for p in rel.parts]
    return "/".join(parts)



def configure_cloudinary() -> None:
    env_path = Path(__file__).resolve().parent / ".env"
    # Always load the project's .env so CLOUDINARY_* keys are guaranteed.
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
    """
    Convert src -> WebP at dst.
    If longest side > hd_max_side, downscale so longest side == hd_max_side.
    """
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
    return dst_path, meta


def upload_to_cloudinary(
    webp_path: Path,
    *,
    public_id: str,
    folder: Optional[str],
    overwrite: bool,
) -> Dict[str, Any]:
    options: Dict[str, Any] = {
        "resource_type": "image",
        "public_id": public_id,
        "overwrite": overwrite,
        "unique_filename": False,
        "use_filename": False,
    }
    if folder:
        options["folder"] = folder

    res = cloudinary.uploader.upload(str(webp_path), **options)

    return {
        "public_id": res.get("public_id"),
        "secure_url": res.get("secure_url"),
        "bytes": res.get("bytes"),
        "format": res.get("format"),
        "width": res.get("width"),
        "height": res.get("height"),
    }


def iter_images(input_dir: Path) -> List[Path]:
    files: List[Path] = []
    for p in input_dir.rglob("*"):
        if p.is_file() and p.suffix.lower() in SUPPORTED_EXTS:
            files.append(p)
    return sorted(files)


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

    images = iter_images(input_dir)
    if not images:
        print(f"No supported images found in: {input_dir}")
        return 0

    results: List[Dict[str, Any]] = []

    with tempfile.TemporaryDirectory(prefix="webp_tmp_") as tmpdir:
        tmpdir_path = Path(tmpdir)

        for src in images:
            rel_no_ext = safe_rel_no_ext(input_dir, src)
            dst_webp = tmpdir_path / (rel_no_ext + ".webp")

            try:
                _, meta = make_webp(
                    src,
                    dst_webp,
                    quality=WEBP_QUALITY,
                    hd_max_side=HD_MAX_SIDE,
                    lossless_if_alpha=LOSSLESS_IF_ALPHA,
                )

                upload_info = upload_to_cloudinary(
                    dst_webp,
                    public_id=rel_no_ext,
                    folder=CLOUDINARY_FOLDER,
                    overwrite=OVERWRITE_EXISTING,
                )

                results.append(
                    {
                        "source": str(src),
                        "public_id": upload_info["public_id"],
                        "url": upload_info["secure_url"],
                        "bytes": upload_info["bytes"],
                        "format": upload_info["format"],
                        "width": upload_info["width"],
                        "height": upload_info["height"],
                        "meta": meta,
                    }
                )

                print(f"OK  {src.name} -> {upload_info['public_id']}")

            except Exception as e:
                print(f"FAIL {src} :: {e}", file=sys.stderr)
                results.append({"source": str(src), "error": str(e)})

    # Write JSON outputs in the same folder as INPUT_DIR
    dir_uploaded_json = DIR_UPLOADED_JSON.expanduser().resolve()
    if not dir_uploaded_json.exists() or not dir_uploaded_json.is_dir():
        dir_uploaded_json.mkdir(parents=True, exist_ok=True)
    ts = datetime.now().strftime("%Y-%m-%d_%H-%M-%S")
    uploaded_file_json =   Path(f"uploaded_files_report_{ts}.json")
    uploaded_file_manifies =   Path(f"upload_manifest_report_{ts}.json")
    manifest_path = (dir_uploaded_json / uploaded_file_manifies)
    simple_path = (dir_uploaded_json / uploaded_file_json)

    manifest_path.write_text(json.dumps(results, indent=2, ensure_ascii=False), encoding="utf-8")

    simple_list = [{"public_id": r.get("public_id"), "url": r.get("url")} for r in results if r.get("url")]
    simple_path.write_text(json.dumps(simple_list, indent=2, ensure_ascii=False), encoding="utf-8")

    print("\n=== Saved JSON files ===")
    print(f"- {simple_path}")
    print(f"- {manifest_path}")

    print("\n=== Uploaded files (public_id + url) ===")
    print(json.dumps(simple_list, indent=2, ensure_ascii=False))

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
