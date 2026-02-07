import os
import json
import argparse
from pathlib import Path
from datetime import datetime
from typing import Dict, Any, List, Optional
from urllib.parse import urlparse

from dotenv import load_dotenv
import cloudinary
import cloudinary.api


def configure_cloudinary() -> None:
    """
    Loads credentials from .env located next to this script.

    Supported:
      - CLOUDINARY_URL=cloudinary://API_KEY:API_SECRET@CLOUD_NAME
      - or CLOUDINARY_CLOUD_NAME / CLOUDINARY_API_KEY / CLOUDINARY_API_SECRET
    """
    env_path = Path(__file__).resolve().parent / ".env"
    load_dotenv(dotenv_path=env_path, override=True)

    cloudinary_url = os.environ.get("CLOUDINARY_URL")
    if cloudinary_url:
        cloudinary_url = cloudinary_url.strip().strip('"').strip("'")
        u = urlparse(cloudinary_url)

        api_key = u.username
        api_secret = u.password
        cloud_name = u.hostname

        if not (cloud_name and api_key and api_secret):
            raise RuntimeError(f"Invalid CLOUDINARY_URL in {env_path}")

        cloudinary.config(cloud_name=cloud_name, api_key=api_key, api_secret=api_secret, secure=True)
        return

    cloud_name = os.environ.get("CLOUDINARY_CLOUD_NAME")
    api_key = os.environ.get("CLOUDINARY_API_KEY")
    api_secret = os.environ.get("CLOUDINARY_API_SECRET")

    if not (cloud_name and api_key and api_secret):
        raise RuntimeError(
            f"Missing Cloudinary credentials. Expected .env at: {env_path}\n"
            "Set CLOUDINARY_URL OR CLOUDINARY_CLOUD_NAME/CLOUDINARY_API_KEY/CLOUDINARY_API_SECRET."
        )

    cloudinary.config(cloud_name=cloud_name, api_key=api_key, api_secret=api_secret, secure=True)


def _ensure_trailing_slash(s: str) -> str:
    return s if s.endswith("/") else s + "/"


def list_assets_by_prefix(
    prefix: str,
    *,
    resource_type: str = "image",
    delivery_type: str = "upload",
    max_results: int = 500,
) -> List[Dict[str, Any]]:
    """
    Lists assets whose public_id starts with prefix (includes subfolders).
    Uses Admin API resources() with prefix + next_cursor pagination.
    """
    out: List[Dict[str, Any]] = []
    cursor: Optional[str] = None

    while True:
        opts: Dict[str, Any] = {
            "type": delivery_type,
            "prefix": prefix,
            "max_results": max_results,
        }
        if cursor:
            opts["next_cursor"] = cursor

        res = cloudinary.api.resources(resource_type=resource_type, **opts)
        for r in res.get("resources", []):
            out.append(
                {
                    "public_id": r.get("public_id"),
                    "asset_folder": r.get("asset_folder"),
                    "secure_url": r.get("secure_url"),
                    "format": r.get("format"),
                    "bytes": r.get("bytes"),
                    "width": r.get("width"),
                    "height": r.get("height"),
                    "created_at": r.get("created_at"),
                }
            )

        cursor = res.get("next_cursor")
        if not cursor:
            break

    return out


def list_subfolders(folder: str, *, max_results: int = 500) -> List[str]:
    """
    Lists all subfolders recursively (bottom-up order not required here).
    Uses Admin API folders endpoint via cloudinary.api.subfolders().
    """
    folder = folder.strip().strip("/")
    if folder == "":
        # root
        res = cloudinary.api.root_folders(max_results=max_results)
        return [f["path"] for f in res.get("folders", []) if "path" in f]

    discovered: List[str] = []
    stack: List[str] = [folder]

    while stack:
        current = stack.pop()
        cursor: Optional[str] = None

        while True:
            opts: Dict[str, Any] = {"max_results": max_results}
            if cursor:
                opts["next_cursor"] = cursor

            res = cloudinary.api.subfolders(current, **opts)
            folders = res.get("folders", [])
            for f in folders:
                p = f.get("path")
                if p:
                    discovered.append(p)
                    stack.append(p)

            cursor = res.get("next_cursor")
            if not cursor:
                break

    # sort for nicer display (shallow -> deep)
    discovered.sort()
    return discovered


def insert_asset_into_tree(tree: Dict[str, Any], public_id: str, payload: Dict[str, Any], root_prefix: str) -> None:
    """
    Build nested dict tree from public_id paths.
    """
    # Remove root_prefix from public_id for display (optional)
    display_id = public_id
    if root_prefix and public_id.startswith(root_prefix):
        display_id = public_id[len(root_prefix):]

    parts = [p for p in display_id.split("/") if p]
    node = tree
    for i, part in enumerate(parts):
        is_leaf = (i == len(parts) - 1)
        if is_leaf:
            node.setdefault("files", [])
            node["files"].append({"name": part, **payload})
        else:
            node.setdefault("folders", {})
            node["folders"].setdefault(part, {"folders": {}, "files": []})
            node = node["folders"][part]


def ensure_folder_path_in_tree(tree: Dict[str, Any], folder_path: str, root_prefix: str) -> None:
    """
    Ensure folder nodes exist in the tree even if empty (based on subfolders list).
    """
    p = folder_path.strip().strip("/")
    if root_prefix and p.startswith(root_prefix.strip("/")):
        # convert folder to relative-from-root_prefix
        rp = root_prefix.strip("/")
        if p == rp:
            rel = ""
        elif p.startswith(rp + "/"):
            rel = p[len(rp) + 1 :]
        else:
            rel = p
    else:
        rel = p

    if not rel:
        return

    parts = [x for x in rel.split("/") if x]
    node = tree
    for part in parts:
        node.setdefault("folders", {})
        node["folders"].setdefault(part, {"folders": {}, "files": []})
        node = node["folders"][part]


def asset_exists(public_id: str, *, resource_type: str, delivery_type: str) -> Dict[str, Any]:
    """
    Checks existence by querying Admin API 'resource' (details by public ID).
    """
    try:
        r = cloudinary.api.resource(public_id, resource_type=resource_type, type=delivery_type)
        return {
            "exists": True,
            "public_id": r.get("public_id"),
            "secure_url": r.get("secure_url"),
            "format": r.get("format"),
            "bytes": r.get("bytes"),
            "width": r.get("width"),
            "height": r.get("height"),
            "created_at": r.get("created_at"),
        }
    except Exception as e:
        return {"exists": False, "public_id": public_id, "error": str(e)}


def folder_exists(folder: str) -> Dict[str, Any]:
    """
    Checks existence by calling subfolders(folder).
    If folder doesn't exist, Cloudinary typically errors.
    """
    folder = folder.strip().strip("/")
    try:
        res = cloudinary.api.subfolders(folder, max_results=1)
        # if call succeeded, folder exists (even if empty)
        return {"exists": True, "folder": folder, "sample_subfolders": res.get("folders", [])}
    except Exception as e:
        return {"exists": False, "folder": folder, "error": str(e)}


def main() -> int:
    parser = argparse.ArgumentParser(description="Cloudinary: list assets/folders as nested JSON tree + existence checks")
    parser.add_argument("--folder", default=None, help="Folder path (e.g. my-assets). Builds tree under that folder.")
    parser.add_argument("--prefix", default=None, help="Prefix for public_id listing (e.g. my-assets/ or my-assets/products/).")
    parser.add_argument("--out", default=None, help="Output JSON path. Default: <project>/cloudinary_tree.json")
    parser.add_argument("--resource-type", default="image", choices=["image", "video", "raw"], help="Resource type")
    parser.add_argument("--type", dest="delivery_type", default="upload", help="Delivery type (usually upload)")
    parser.add_argument("--check-public-id", default=None, help="Check if a specific public_id exists")
    parser.add_argument("--check-folder", default=None, help="Check if a folder exists")
    args = parser.parse_args()

    configure_cloudinary()

    report: Dict[str, Any] = {
        "generated_at": datetime.utcnow().isoformat() + "Z",
        "resource_type": args.resource_type,
        "delivery_type": args.delivery_type,
    }

    if args.check_public_id:
        report["check_public_id"] = asset_exists(
            args.check_public_id, resource_type=args.resource_type, delivery_type=args.delivery_type
        )

    if args.check_folder:
        report["check_folder"] = folder_exists(args.check_folder)

    tree_root: Dict[str, Any] = {"folders": {}, "files": []}

    # Build tree listing if requested
    if args.folder or args.prefix:
        if args.prefix:
            prefix = args.prefix.strip()
        else:
            prefix = _ensure_trailing_slash(args.folder.strip().strip("/"))

        report["listing_prefix"] = prefix

        assets = list_assets_by_prefix(
            prefix,
            resource_type=args.resource_type,
            delivery_type=args.delivery_type,
            max_results=500,
        )
        report["assets_count"] = len(assets)

        # Insert assets into tree
        for a in assets:
            public_id = a.get("public_id") or ""
            if not public_id:
                continue
            insert_asset_into_tree(
                tree_root,
                public_id=public_id,
                payload={
                    "public_id": public_id,
                    "url": a.get("secure_url"),
                    "bytes": a.get("bytes"),
                    "format": a.get("format"),
                    "width": a.get("width"),
                    "height": a.get("height"),
                    "created_at": a.get("created_at"),
                },
                root_prefix=prefix,
            )

        # Ensure folder structure nodes exist (optional but useful)
        if args.folder:
            try:
                subfolders = list_subfolders(args.folder)
                report["subfolders_count"] = len(subfolders)
                for sf in subfolders:
                    ensure_folder_path_in_tree(tree_root, sf, root_prefix=args.folder.strip().strip("/"))
                report["subfolders"] = subfolders
            except Exception as e:
                report["subfolders_error"] = str(e)

        report["tree"] = tree_root

    out_path = Path(args.out) if args.out else (Path(__file__).resolve().parent / "cloudinary_tree.json")
    out_path.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"Saved: {out_path}")
    print(json.dumps(report, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
