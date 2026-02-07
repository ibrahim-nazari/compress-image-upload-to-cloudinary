Below is a complete `README.md` that documents **all scripts** we created: uploader, delete, and tree/list/existence checker. Copy it into `my_uploader/README.md`.

# Cloudinary Image Pipeline (Compress → WebP → Upload) + Admin Tools (List/Tree/Delete)

This repo contains Python scripts to:

1. Convert images in a local folder to **WebP**, downscale large images to **HD**, then **upload to Cloudinary**.
2. **List** Cloudinary assets and output a **nested JSON tree** (folders + files).
3. **Delete** a single asset, delete by prefix, or delete an entire folder (assets + then remove empty folders).

## Project Structure

```markdown
my-uploader/
.env # Cloudinary credentials (DO NOT COMMIT)
.gitignore
requirements.txt
process_images_to_cloudinary.py
cloudinary_tree.py
cloudinary_delete.py
images/ # input images (default)
```

---

## Requirements

- Python 3.9+ recommended

Install dependencies:

```bash
python -m pip install -r requirements.txt
```

`requirements.txt`:

- `pillow`
- `cloudinary`
- `python-dotenv`

---

## Cloudinary Credentials

Create a `.env` file in the project root (same folder as scripts):

### Option A (recommended): 3 variables

```env
CLOUDINARY_CLOUD_NAME=YOUR_CLOUD_NAME
CLOUDINARY_API_KEY=YOUR_API_KEY
CLOUDINARY_API_SECRET=YOUR_API_SECRET
```

**Use only one method** (A or B). Keeping both makes debugging harder.

---

## Virtual Environment (recommended)

### Create venv

```bash
python -m venv .venv
```

### Activate

**Windows PowerShell**

```powershell
.\.venv\Scripts\Activate.ps1
```

**Windows cmd**

```bat
.\.venv\Scripts\activate.bat
```

**macOS/Linux**

```bash
source .venv/bin/activate
```

### Install deps into venv

```bash
python -m pip install -r requirements.txt
```

---

## 1) Upload Script (Compress → HD → WebP → Cloudinary)

### File

`process_images_to_cloudinary.py`

### What it does

- Reads images recursively from `INPUT_DIR`
- If an image is large (longest side > `HD_MAX_SIDE`), it downscales to HD
- Converts to WebP
- Uploads to Cloudinary under `CLOUDINARY_FOLDER` (optional)
- Writes JSON outputs **into the same folder as the input images**:
  - `uploaded_files.json` (simple list: `{public_id, url}`)
  - `upload_manifest.json` (full details, errors, metadata)

### Configuration (hardcoded)

Edit at the top of the file:

- `INPUT_DIR` — local folder containing images
- `CLOUDINARY_FOLDER` — Cloudinary folder name (or `None`)
- `WEBP_QUALITY` — WebP quality (typical 70–85)
- `HD_MAX_SIDE` — default 1920
- `LOSSLESS_IF_ALPHA` — if True, transparency images may be lossless
- `OVERWRITE_EXISTING` — overwrite same public_id or not

Example defaults:

```py
INPUT_DIR = Path("./images")
CLOUDINARY_FOLDER = "my-assets"
WEBP_QUALITY = 80
HD_MAX_SIDE = 1920
LOSSLESS_IF_ALPHA = True
OVERWRITE_EXISTING = False
```

### Run

```bash
python process_images_to_cloudinary.py
```

### Outputs

Inside `INPUT_DIR` (e.g. `./images/`):

- `uploaded_files.json`
- `upload_manifest.json`

---

## 2) Tree/List Script (Nested JSON + Existence Checks)

### File

`cloudinary_tree.py`

### What it does

- Lists assets under a folder/prefix using the Cloudinary Admin API
- Outputs a nested JSON structure (`tree`) based on `public_id` path segments
- Can check if a file (public_id) exists
- Can check if a folder exists

### Run: Build a tree for a folder

```bash
python cloudinary_tree.py --folder "my-assets"
```

### Run: Build a tree by prefix

```bash
python cloudinary_tree.py --prefix "my-assets/products/"
```

### Run: Check if a file exists

```bash
python cloudinary_tree.py --check-public-id "my-assets/products/item-1"
```

### Run: Check if a folder exists

```bash
python cloudinary_tree.py --check-folder "my-assets/products"
```

### Output

Creates `cloudinary_tree.json` next to the script by default.

---

## 3) Delete Script (Public ID / Prefix / Folder)

### File

`cloudinary_delete.py`

### Safety

The script defaults to **dry-run**. Nothing is deleted unless you pass `--execute`.

### Delete ONE asset by public_id (dry-run)

```bash
python cloudinary_delete.py --public-id "my-assets/some_image"
```

### Delete ONE asset by public_id (execute)

```bash
python cloudinary_delete.py --public-id "my-assets/some_image" --execute
```

### Delete everything in a folder (dry-run)

```bash
python cloudinary_delete.py --folder "my-assets"
```

### Delete everything in a folder (execute)

This:

1. Deletes all assets with that prefix
2. Deletes subfolders (bottom-up)
3. Deletes the root folder

```bash
python cloudinary_delete.py --folder "my-assets" --execute
```

### Delete by prefix (execute)

```bash
python cloudinary_delete.py --prefix "my-assets/products/" --execute
```

### Output

Creates a report file, e.g.:

- `cloudinary_delete_report_YYYYMMDD_HHMMSS.json`

---

## Common Issues

### VS Code not using `.venv` by default

- In VS Code: `Ctrl+Shift+P` → **Python: Select Interpreter** → choose `.venv`
- Use installs with: `python -m pip ...` (ensures correct interpreter)

---

## Notes / Behavior

- Upload uses deterministic public IDs based on the relative file path (without extension).
- Subfolders in local input are preserved as Cloudinary path segments.
- The uploader does **not** overwrite originals.
- Temporary WebP files are created during processing and removed automatically.
