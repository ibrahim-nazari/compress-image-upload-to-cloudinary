import os
import sys
import json
import argparse
from pathlib import Path
from datetime import datetime
from urllib.parse import urlparse
from typing import Dict, Any, List, Optional

from dotenv import load_dotenv
import cloudinary
import cloudinary.uploader
import cloudinary.api
DIR_DELETED_JSON = Path("./uploaded_report")

def configure_cloudinary() -> None:
    """
    Loads credentials from .env in the same folder as this script.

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


def ensure_trailing_slash(prefix: str) -> str:
    # Cloudinary prefix deletes for folders typically require trailing "/" to match folder paths
    return prefix if prefix.endswith("/") else prefix + "/"


def delete_one_public_id(
    public_id: str,
    *,
    resource_type: str,
    invalidate: bool,
    execute: bool,
) -> Dict[str, Any]:
    if not execute:
        return {"action": "dry_run_destroy", "public_id": public_id, "resource_type": resource_type, "invalidate": invalidate}

    res = cloudinary.uploader.destroy(public_id, resource_type=resource_type, invalidate=invalidate)
    return {"action": "destroy", "public_id": public_id, "resource_type": resource_type, "invalidate": invalidate, "result": res}


def delete_by_prefix(
    prefix: str,
    *,
    resource_type: str,
    delivery_type: str,
    invalidate: bool,
    execute: bool,
) -> Dict[str, Any]:
    """
    Deletes assets whose public_id starts with prefix.
    For folder deletes, pass prefix like: "my-folder/subfolder/" (note trailing slash).
    """
    if not execute:
        return {
            "action": "dry_run_delete_resources_by_prefix",
            "prefix": prefix,
            "resource_type": resource_type,
            "type": delivery_type,
            "invalidate": invalidate,
        }

    res = cloudinary.api.delete_resources_by_prefix(
        prefix,
        resource_type=resource_type,
        type=delivery_type,
        invalidate=invalidate,
    )
    return {
        "action": "delete_resources_by_prefix",
        "prefix": prefix,
        "resource_type": resource_type,
        "type": delivery_type,
        "invalidate": invalidate,
        "result": res,
    }


def list_all_subfolders(folder: str) -> List[str]:
    """
    Returns all descendant subfolder paths (not including the root folder itself).
    Handles pagination with next_cursor when present.
    """
    to_visit = [folder]
    found: List[str] = []

    while to_visit:
        current = to_visit.pop()
        cursor: Optional[str] = None

        while True:
            opts = {}
            if cursor:
                opts["next_cursor"] = cursor

            res = cloudinary.api.subfolders(current, **opts)
            folders = res.get("folders", [])
            for f in folders:
                path = f.get("path")
                if path:
                    found.append(path)
                    to_visit.append(path)

            cursor = res.get("next_cursor")
            if not cursor:
                break

    # delete deepest folders first
    found.sort(key=len, reverse=True)
    return found


def delete_empty_folder(folder_path: str, *, execute: bool) -> Dict[str, Any]:
    if not execute:
        return {"action": "dry_run_delete_folder", "folder": folder_path}

    # delete_folder requires folder to be empty
    res = cloudinary.api.delete_folder(folder_path)
    return {"action": "delete_folder", "folder": folder_path, "result": res}


def main() -> int:
    parser = argparse.ArgumentParser(description="Delete Cloudinary assets by public_id or folder/prefix (safe by default).")
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--public-id", help="Delete a single asset by public_id (no extension).")
    group.add_argument("--prefix", help="Delete assets by prefix. For folders, use e.g. my-folder/sub/ (trailing slash recommended).")
    group.add_argument("--folder", help="Delete ALL assets in folder (and subfolders), then remove empty folders.")

    parser.add_argument("--resource-type", default="image", choices=["image", "video", "raw"], help="Cloudinary resource_type.")
    parser.add_argument("--type", dest="delivery_type", default="upload", help="Delivery type (usually 'upload').")
    parser.add_argument("--invalidate", action="store_true", help="Invalidate CDN cached copies.")
    parser.add_argument("--execute", action="store_true", help="Actually perform deletion. Without this, it's dry-run.")
    parser.add_argument("--report", default=None, help="Write JSON report to this file. Default: ./cloudinary_delete_report_<ts>.json")

    args = parser.parse_args()

    try:
        configure_cloudinary()
    except Exception as e:
        print(f"ERROR: {e}", file=sys.stderr)
        return 2

    actions: List[Dict[str, Any]] = []

    try:
        if args.public_id:
            actions.append(
                delete_one_public_id(
                    args.public_id,
                    resource_type=args.resource_type,
                    invalidate=args.invalidate,
                    execute=args.execute,
                )
            )

        elif args.prefix:
            prefix = args.prefix
            actions.append(
                delete_by_prefix(
                    prefix,
                    resource_type=args.resource_type,
                    delivery_type=args.delivery_type,
                    invalidate=args.invalidate,
                    execute=args.execute,
                )
            )

        elif args.folder:
            folder = args.folder.strip().strip("/")

            # 1) Delete assets under folder (prefix delete; must include trailing slash)
            prefix = ensure_trailing_slash(folder)
            actions.append(
                delete_by_prefix(
                    prefix,
                    resource_type=args.resource_type,
                    delivery_type=args.delivery_type,
                    invalidate=args.invalidate,
                    execute=args.execute,
                )
            )

            # 2) Delete empty subfolders bottom-up, then delete root folder
            subfolders = list_all_subfolders(folder)
            actions.append({"action": "subfolders_found", "folder": folder, "count": len(subfolders), "folders": subfolders})

            for sf in subfolders:
                actions.append(delete_empty_folder(sf, execute=args.execute))

            actions.append(delete_empty_folder(folder, execute=args.execute))

    except Exception as e:
        actions.append({"error": str(e)})
    dir_deleted_json = DIR_DELETED_JSON.expanduser().resolve()
    if not dir_deleted_json.exists() or not dir_deleted_json.is_dir():
        dir_deleted_json.mkdir(parents=True, exist_ok=True)
 
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    report_path =   Path(f"cloudinary_delete_report_{ts}.json")
    deleted_path = (dir_deleted_json / report_path)
    deleted_path.write_text(json.dumps(actions, indent=2, ensure_ascii=False), encoding="utf-8")

    print(f"\nReport written: {deleted_path.resolve()}")
    print(json.dumps(actions, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
