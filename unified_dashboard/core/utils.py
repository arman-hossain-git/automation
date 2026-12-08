"""
core/utils.py
=============
Shared utility functions reused across all automation modules.
"""

import os
import re
import csv
import hashlib
import datetime
import unicodedata


# ---------------------------------------------------------------------------
# File utilities
# ---------------------------------------------------------------------------

def file_content_hash(path: str) -> str:
    """Return the SHA-256 hex-digest of a file's contents."""
    return compute_file_sha256(path)


def compute_file_sha256(path: str) -> str:
    """Return the SHA-256 hex-digest of a file's contents."""
    h = hashlib.sha256()
    with open(path, 'rb') as f:
        for chunk in iter(lambda: f.read(65536), b''):
            h.update(chunk)
    return h.hexdigest()


def is_duplicate_filename_pattern(filename: str) -> bool:
    """Return True if *filename* appears to be a duplicate copy based on common
    naming patterns, e.g., 'file__2.pdf', 'file (1).pdf', 'file - Copy.pdf', 'file_copy.pdf'.
    """
    if not filename:
        return False
    base, _ = os.path.splitext(filename)
    base_lower = base.lower().strip()
    if re.search(r'(__\d{1,4}|\(\d{1,4}\)|[ _-]copy(?:\s*\(\d+\))?)$', base_lower):
        return True
    m = re.search(r'_(\d{1,2})$', base_lower)
    if m and int(m.group(1)) > 0:
        return True
    return False


def sort_key_for_source_dedup(filename: str):
    """Sort key that prioritizes canonical/original filenames over duplicate copies:
    1. Files without duplicate suffix come before duplicate-suffixed files.
    2. Shorter filenames come before longer filenames.
    3. Natural / alphabetical order as deterministic tiebreaker.
    """
    base, _ = os.path.splitext(filename)
    has_dup = 1 if is_duplicate_filename_pattern(filename) else 0
    return (has_dup, len(base), filename.lower())


def deduplicate_local_files_by_sha256(
    files: list[str],
    folder_path: str,
    log_func=None
) -> tuple[list[str], dict[str, dict], dict[str, str]]:
    """Scan *files* in *folder_path*, compute SHA-256 hashes, and deduplicate identical files.
    If multiple files have identical SHA-256 hashes:
      - The first one (prioritizing canonical names without duplicate suffixes) is kept.
      - Later files with the same SHA-256 are identified as duplicates.

    Returns:
      (unique_files, duplicate_info, calculated_hashes)
      - unique_files: list[str] of filenames to upload (first file only for each hash)
      - duplicate_info: dict[str, dict] mapping dup_filename -> {
            'first_file': str,
            'sha256': str,
            'path': str,
            'size': int
        }
      - calculated_hashes: dict[str, str] mapping full_path -> sha256
    """
    if not files or not os.path.isdir(folder_path):
        return files, {}, {}

    # Sort files so canonical/original names are encountered first
    sorted_files = sorted(files, key=sort_key_for_source_dedup)

    unique_files: list[str] = []
    duplicate_info: dict[str, dict] = {}
    calculated_hashes: dict[str, str] = {}
    seen_hashes: dict[str, str] = {}  # sha256 -> first_filename

    for fn in sorted_files:
        fp = os.path.join(folder_path, fn)
        if not os.path.isfile(fp):
            unique_files.append(fn)
            continue

        try:
            h = compute_file_sha256(fp)
            calculated_hashes[fp] = h
        except Exception as e:
            if log_func:
                log_func('debug', f"Could not compute SHA-256 for '{fn}': {e}")
            unique_files.append(fn)
            continue

        if h in seen_hashes:
            first_fn = seen_hashes[h]
            try:
                f_size = os.path.getsize(fp)
            except OSError:
                f_size = 0
            duplicate_info[fn] = {
                'first_file': first_fn,
                'sha256': h,
                'path': fp,
                'size': f_size,
            }
            if log_func:
                log_func('info', f"[LOCAL CONTENT DUPLICATE] '{fn}' has identical SHA-256 ({h[:10]}...) to earlier file '{first_fn}' — keeping first file only.")
        else:
            seen_hashes[h] = fn
            unique_files.append(fn)

    return unique_files, duplicate_info, calculated_hashes



def remove_empty_dirs(root_dir: str) -> None:
    """Recursively remove empty directories under *root_dir* (bottom-up).
    Useful as a post-run cleanup for stray empty folders left by skipped rows
    or failed downloads."""
    if not root_dir or not os.path.isdir(root_dir):
        return
    for current_dir, subdirs, files in os.walk(root_dir, topdown=False):
        if current_dir == root_dir:
            continue
        try:
            if not os.listdir(current_dir):
                os.rmdir(current_dir)
        except OSError:
            pass


def build_output_path(
    template: str,
    base_download_dir: str,
    student_id: str,
    segment: str,
    category: str,
    filename: str,
    csv_folders: list[str] | None = None,
) -> str:
    """
    Build destination directory path based on a customizable folder hierarchy template.

    Supported placeholders:
      - {studentId} : Record / Student ID (e.g. '10245')
      - {segment}   : Segment widget title (e.g. 'Summary', 'Actions')
      - {category}  : Row category (e.g. 'Transcripts', 'Files')
      - {ext}       : File extension without dot (e.g. 'pdf')
      - {date}      : Current date ISO format ('YYYY-MM-DD')
      - {folders}   : Optional nested folder path from selected CSV columns

    If *csv_folders* is provided and neither ``{folders}`` nor ``{csv_folders}``
    is in *template*, the sanitized CSV folder segments are prepended as parent
    folders directly under *base_download_dir*.

    Default template: '{studentId}/{segment}/{category}'
    """
    if not template or not template.strip():
        if not csv_folders:
            template = "{studentId}/{segment}/{category}"
        else:
            template = ""

    sid_clean = sanitize_filename(student_id.strip())
    seg_clean = sanitize_filename(segment.strip()) if segment and segment != "Uncategorized" else ""
    cat_clean = sanitize_filename(category.strip()) if category and category != "Uncategorized" else ""
    ext_clean = os.path.splitext(filename)[1].lstrip('.').lower() or "file"
    today_str = datetime.date.today().isoformat()

    folder_parts: list[str] = []
    for raw_folder in (csv_folders or []):
        if not raw_folder or not str(raw_folder).strip():
            continue
        for seg in str(raw_folder).replace('\\', '/').split('/'):
            seg_s = seg.strip()
            if not seg_s or seg_s in ('.', '..'):
                continue
            folder_parts.append(sanitize_filename(seg_s))

    folders_str = "/".join(folder_parts)
    has_folders_token = "{folders}" in template or "{csv_folders}" in template

    # Replace placeholders
    rendered = (
        template.replace("{studentId}", sid_clean)
                .replace("{student_id}", sid_clean)
                .replace("{segment}", seg_clean)
                .replace("{category}", cat_clean)
                .replace("{ext}", ext_clean)
                .replace("{date}", today_str)
                .replace("{folders}", folders_str)
                .replace("{csv_folders}", folders_str)
    )

    # Split into folder parts, filtering out empty ones (e.g., if segment is blank)
    parts = [p.strip() for p in rendered.replace('\\', '/').split('/') if p.strip()]
    if folder_parts and not has_folders_token:
        parts = folder_parts + parts

    target_dir = os.path.join(base_download_dir, *parts) if parts else base_download_dir
    os.makedirs(target_dir, exist_ok=True)
    return target_dir


def sanitize_filename(name: str) -> str:
    """Strip characters that are invalid in Windows file/folder names."""
    if not name:
        return "Uncategorized"
    name = name.replace('\n', ' ').replace('\r', ' ')
    for ch in '<>:"/\\|?*':
        name = name.replace(ch, '_')
    name = ' '.join(name.split())
    if len(name) > 100:
        name = name[:100]
    return name.strip() or "Uncategorized"


# ---------------------------------------------------------------------------
# Orbund Allowed File Types & MIME Types
# ---------------------------------------------------------------------------

ORBUND_ALLOWED_FILE_TYPES: dict[str, str] = {
    'txt': 'text/plain',
    'png': 'image/png',
    'jpeg': 'image/jpeg',
    'doc': 'application/msword',
    'pdf': 'application/pdf',
    'docx': 'application/vnd.openxmlformats-officedocument.wordprocessingml.document',
    'xls': 'application/vnd.ms-excel',
    'xlsx': 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
    'ppt': 'application/vnd.ms-powerpoint',
    'pptx': 'application/vnd.openxmlformats-officedocument.presentationml.presentation',
    'jpg': 'image/jpeg',
    'gif': 'image/gif',
    'ico': 'image/x-icon',
    'bmp': 'image/x-ms-bmp',
    'svg': 'image/svg+xml',
    'tif': 'image/tiff',
    'tiff': 'image/tiff',
    'mp3': 'audio/mpeg',
    'ogg': 'audio/ogg',
    'm4a': 'audio/mp4',
    'flv': 'video/x-flv',
    'm4v': 'video/mp4',
    'mp4': 'video/mp4',
    'mpeg': 'video/mpeg',
    'mpg': 'video/mpeg',
    '3gpp': 'video/3gpp',
    '3gp': 'video/3gpp',
    'avi': 'video/x-msvideo',
    'mov': 'video/quicktime',
    'wmv': 'video/x-ms-wmv',
    'rar': 'application/x-rar-compressed',
    'pkt': 'application/octet-stream',
    'ai': 'application/postscript',
    'psd': 'application/octet-stream',
    'indd': 'application/octet-stream',
    'sketch': 'application/octet-stream',
    'fig': 'application/octet-stream',
    'xd': 'application/octet-stream',
    'dwg': 'application/octet-stream',
    'dxf': 'application/octet-stream',
    'qbm': 'application/octet-stream',
    'qbw': 'application/octet-stream',
}

ORBUND_ALLOWED_EXTENSIONS: set[str] = set(ORBUND_ALLOWED_FILE_TYPES.keys())


def extract_file_extension(filename_or_ext: str) -> str:
    """Extract lowercased extension without leading dot from filename, path, or extension string."""
    if not filename_or_ext:
        return ''
    s = filename_or_ext.strip().lower()
    if '.' in s:
        return s.rsplit('.', 1)[1].strip()
    return s.strip()


def get_effective_orbund_extensions() -> dict[str, str]:
    """Return the merged, runtime-effective map of allowed Orbund extensions → MIME types.

    Computation (in order):
      1. Start with built-in ``ORBUND_ALLOWED_FILE_TYPES`` (never mutated).
      2. Remove any extensions the user has explicitly disabled in Settings.
      3. Merge in any extra extensions the user has added in Settings.

    This is recomputed on every call so Settings changes are picked up
    immediately without an app restart.  The underlying constants are
    never modified.
    """
    try:
        from core.settings_manager import settings
        disabled: list = settings.get("orbund_disabled_extensions", []) or []
        extra: dict = settings.get("orbund_extra_extensions", {}) or {}
    except Exception:
        disabled = []
        extra = {}

    effective = {k: v for k, v in ORBUND_ALLOWED_FILE_TYPES.items()
                 if k not in disabled}
    for ext, mime in extra.items():
        ext_clean = ext.strip().lower().lstrip('.')
        if ext_clean:
            effective[ext_clean] = mime or 'application/octet-stream'
    return effective


def get_effective_orbund_allowed_set() -> set[str]:
    """Return the set of extension strings currently allowed by Orbund (built-in + user additions, minus disabled)."""
    return set(get_effective_orbund_extensions().keys())


def is_orbund_allowed_file_type(filename_or_ext: str) -> bool:
    """Return True if the given filename or extension is accepted by Orbund (respects user Settings)."""
    return extract_file_extension(filename_or_ext) in get_effective_orbund_allowed_set()


def get_orbund_mime_type(filename_or_ext: str) -> str | None:
    """Return the Orbund MIME type for a given filename or extension, or None if disallowed (respects user Settings)."""
    return get_effective_orbund_extensions().get(extract_file_extension(filename_or_ext))


def sanitize_upload_filename(filename: str) -> str:
    """Sanitize and normalize a filename for reliable upload to Orbund & web portals.

    * Transliterates non-ASCII Unicode characters to plain ASCII equivalents (e.g. ``é`` → ``e``, ``ñ`` → ``n``).
    * Removes characters that break web portal multipart/SQL storage (single/double quotes, apostrophes, backticks).
    * Replaces dots in the base name with underscores to avoid multiple dots triggering portal malformed errors.
    * Replaces unsafe/illegal punctuation and control characters with underscores.
    * Normalizes spaces and collapses consecutive underscores.
    * Enforces safe length cap (<= 100 characters for base name).
    * Returns the cleaned filename with a normalized lowercase extension.
    """
    if not filename:
        return "file"
    filename = filename.strip()
    if '.' in filename:
        base, ext = filename.rsplit('.', 1)
        ext = ext.strip().lower()
    else:
        base, ext = filename, ''

    # Normalize unicode characters to closest ASCII equivalent (e.g. accents: é -> e, ñ -> n)
    base = unicodedata.normalize('NFKD', base)
    base = base.encode('ascii', 'ignore').decode('ascii')

    # Common readable character replacements
    base = base.replace('&', 'and').replace('@', 'at')

    # Strip quote variations completely
    for q in ("'", '"', '`', '\u2018', '\u2019', '\u201c', '\u201d'):
        base = base.replace(q, '')

    # Replace invalid/problematic characters with underscores (including dots, slashes, colons, etc.)
    base = re.sub(r'[^A-Za-z0-9_-]+', '_', base)

    # Collapse multiple consecutive underscores / hyphens
    base = re.sub(r'[-_]{2,}', '_', base)
    base = re.sub(r'_+', '_', base)

    # Strip leading/trailing underscores, hyphens, dots, spaces
    base = base.strip('_-. ')

    if not base:
        base = "file"
    if len(base) > 100:
        base = base[:100].rstrip('_-. ')
        if not base:
            base = "file"

    if ext:
        return f"{base}.{ext}"
    return base


# ---------------------------------------------------------------------------
# Time utilities
# ---------------------------------------------------------------------------

def format_timedelta(td: datetime.timedelta) -> str:
    """Format a timedelta as ``HH:MM:SS``."""
    total_seconds = int(td.total_seconds())
    hours, remainder = divmod(total_seconds, 3600)
    minutes, seconds = divmod(remainder, 60)
    return f"{hours:02d}:{minutes:02d}:{seconds:02d}"


def format_bytes(num_bytes: float) -> str:
    """Format byte counts into human-readable strings (e.g. '12.4 MB', '450.2 KB')."""
    if num_bytes is None or num_bytes < 0:
        return "0 B"
    for unit in ['B', 'KB', 'MB', 'GB', 'TB']:
        if abs(num_bytes) < 1024.0 or unit == 'TB':
            if unit in ('B',):
                return f"{int(num_bytes)} {unit}"
            return f"{num_bytes:.2f} {unit}"
        num_bytes /= 1024.0
    return f"{num_bytes:.2f} TB"


def format_speed_bps(bytes_per_sec: float) -> str:
    """Format transfer throughput in B/s, KB/s, or MB/s."""
    if not bytes_per_sec or bytes_per_sec <= 0:
        return "- B/s"
    if bytes_per_sec >= 1024 * 1024:
        return f"{bytes_per_sec / (1024 * 1024):.2f} MB/s"
    elif bytes_per_sec >= 1024:
        return f"{bytes_per_sec / 1024:.1f} KB/s"
    else:
        return f"{int(bytes_per_sec)} B/s"


def format_time_remaining(seconds: float) -> str:
    """Format remaining seconds as user-friendly duration string (e.g. '2m 15s', '< 5s')."""
    if seconds is None or seconds < 0:
        return "Calculating..."
    sec = int(round(seconds))
    if sec < 5:
        return "< 5s"
    elif sec < 60:
        return f"{sec}s"
    else:
        mins, s = divmod(sec, 60)
        if mins < 60:
            return f"{mins}m {s:02d}s"
        else:
            hrs, mins = divmod(mins, 60)
            return f"{hrs}h {mins:02d}m"



# ---------------------------------------------------------------------------
# Credentials & CSV loading
# ---------------------------------------------------------------------------

def load_credentials(path: str, required_keys: list[str] | None = None) -> dict | None:
    """Parse a ``key=value`` credentials text file.

    Lines starting with ``#`` are ignored.  Returns a dict of ``{key: value}``
    (all keys lower-cased), or ``None`` if the file is unreadable or any
    *required_keys* are missing.

    Additional typed keys populated automatically (used by FileExporter):
      - ``extra_extensions``: set of extra file extensions from the csv list.
      - ``exclude_link_text_list``: set of lowercase link texts to exclude.
      - ``min_columns``: int minimum columns per table row (default 2).
    """
    data: dict = {}
    try:
        with open(path, 'r', encoding='utf-8') as f:
            for line in f:
                line = line.strip()
                if line and '=' in line and not line.startswith('#'):
                    key, val = line.split('=', 1)
                    data[key.strip().lower()] = val.strip()
    except Exception:
        return None

    if required_keys and not all(k in data for k in required_keys):
        return None

    # Parse typed fields used by FileExporter
    def _csv_set(key: str) -> set:
        val = data.get(key, '')
        return {v.strip().lower() for v in val.split(',') if v.strip()}

    data['extra_extensions'] = _csv_set('extra_extensions')
    data['exclude_link_text_list'] = _csv_set('exclude_link_text')
    try:
        data['min_columns'] = int(data.get('min_columns') or 2)
    except (ValueError, TypeError):
        data['min_columns'] = 2

    # Optional (used by FileUploader): comma-separated file extensions, no
    # dots, that should be skipped without even attempting an upload, e.g.
    # "unsupported_extensions=exe,dll,bat". Files the target system itself
    # rejects as unsupported are also detected automatically at upload time
    # -- this setting just lets obviously-bad types be skipped instantly.
    data['unsupported_extensions_list'] = _csv_set('unsupported_extensions')

    return data


def _detect_csv_delimiter(sample: str) -> str:
    """Detect comma, semicolon, or tab delimiter from a CSV file header sample."""
    first_line = sample.splitlines()[0] if sample else ""
    if ';' in first_line and ',' not in first_line:
        return ';'
    if '\t' in first_line and ',' not in first_line:
        return '\t'
    return ','


def _is_id_header(norm: str) -> bool:
    return norm in ('studentid', 'id', 'student')


def _is_link_header(norm: str) -> bool:
    return (
        norm in ('link', 'url', 'studentlink', 'transcriptlink')
        or norm.endswith('link')
        or norm.endswith('url')
    )


def read_csv_headers(path: str, exclude_id_link: bool = True) -> list[str]:
    """Return header column names from a student-links CSV file.

    When *exclude_id_link* is True (default), the detected ID and Link columns
    are omitted so only candidate folder/metadata columns are returned.
    """
    try:
        with open(path, mode='r', encoding='utf-8-sig') as f:
            sample = f.read(2048)
            f.seek(0)
            delimiter = _detect_csv_delimiter(sample)
            reader = csv.reader(f, delimiter=delimiter)
            raw_headers = next(reader, [])
            result: list[str] = []
            for h in raw_headers:
                clean = h.strip()
                if not clean:
                    continue
                if exclude_id_link:
                    norm = clean.lower().replace(' ', '').replace('_', '')
                    if _is_id_header(norm) or _is_link_header(norm):
                        continue
                result.append(clean)
            return result
    except Exception:
        return []


def read_links_csv(path: str) -> list[dict]:
    """Parse a student-links CSV file.

    Accepts comma, semicolon, and tab delimiters.  Expects columns whose
    normalised headers (lower-cased, spaces/underscores stripped) match:
    * ID column: ``studentid``, ``id``, or ``student``
    * Link column: ``link``, ``url``, ``studentlink``, ``transcriptlink``, etc.

    Returns a list of ``{'studentId': ..., 'link': ..., 'columns': {...}}``
    dicts, where ``'columns'`` maps each original header name to its cell value.
    """
    students: list[dict] = []
    try:
        with open(path, mode='r', encoding='utf-8-sig') as f:
            sample = f.read(2048)
            f.seek(0)
            delimiter = _detect_csv_delimiter(sample)
            reader = csv.reader(f, delimiter=delimiter)
            raw_headers = next(reader, [])
            clean_headers = [h.strip() for h in raw_headers]
            headers = [h.lower().replace(' ', '').replace('_', '') for h in clean_headers]

            id_idx = link_idx = None
            for idx, h in enumerate(headers):
                if id_idx is None and _is_id_header(h):
                    id_idx = idx
                if link_idx is None and _is_link_header(h):
                    link_idx = idx

            if id_idx is None or link_idx is None:
                return []

            for row in reader:
                if row and len(row) > max(id_idx, link_idx):
                    columns = {
                        clean_headers[i]: row[i].strip()
                        for i in range(min(len(clean_headers), len(row)))
                        if clean_headers[i]
                    }
                    students.append({
                        'studentId': row[id_idx].strip(),
                        'link': row[link_idx].strip(),
                        'columns': columns,
                    })
    except Exception:
        return []
    return students


def filter_valid_students(students: list[dict]) -> list[dict]:
    """Remove header artefacts, row-index numbers, and blank IDs."""
    result = []
    for s in students:
        raw = s['studentId'].strip()
        sid = raw.split('.')[0] if '.' in raw else raw
        if (not sid
                or len(sid) < 3
                or sid.lower() in ('studentid', 'id', 'student')
                or sid == '1'):
            continue
        entry = {'studentId': sid, 'link': s['link']}
        if 'columns' in s and isinstance(s['columns'], dict):
            entry['columns'] = s['columns']
        result.append(entry)
    return result


# ---------------------------------------------------------------------------
# Folder helpers (used by uploaders)
# ---------------------------------------------------------------------------

def list_category_folders(student_root_folder: str) -> list[dict]:
    """Return a sorted list of category entries under *student_root_folder*.

    Each entry is ``{'name': str, 'path': str, 'files': [str, ...],
    'is_root': bool}``.

    Two kinds of entries are produced:

    * **Sub-folder entries** – immediate child directories become named
      categories (``is_root=False``).  The uploader will create / navigate
      into a matching folder in Orbund before uploading.
    * **Root-level entry** – files sitting *directly* in
      *student_root_folder* (not inside any sub-folder) are collected into a
      single entry with ``is_root=True`` and an empty name.  The uploader
      will upload these files straight into the target parent location in
      Orbund without creating any sub-folder.  This entry is appended after
      all sub-folder entries so that named categories are processed first.
    """
    result: list[dict] = []
    if not os.path.isdir(student_root_folder):
        return result

    root_files: list[str] = []

    for entry in sorted(os.listdir(student_root_folder)):
        full_path = os.path.join(student_root_folder, entry)
        if os.path.isdir(full_path):
            files = sorted(
                fn for fn in os.listdir(full_path)
                if os.path.isfile(os.path.join(full_path, fn))
            )
            result.append({'name': entry, 'path': full_path, 'files': files, 'is_root': False})
        elif os.path.isfile(full_path):
            root_files.append(entry)

    if root_files:
        result.append({
            'name':    '',
            'path':    student_root_folder,
            'files':   root_files,
            'is_root': True,
        })

    return result


# ---------------------------------------------------------------------------
# XPath helpers
# ---------------------------------------------------------------------------

def xpath_literal(value: str) -> str:
    """Build a safe XPath string literal for arbitrary text (handles embedded quotes)."""
    if '"' not in value:
        return f'"{value}"'
    if "'" not in value:
        return f"'{value}'"
    parts = value.split('"')
    pieces = [f'"{p}"' for p in parts]
    return "concat(" + ", '\"', ".join(pieces) + ")"


def describe_exception(e: Exception) -> str:
    """Return a compact one-line summary of an exception."""
    msg = str(e).strip()
    first_line = msg.splitlines()[0].strip() if msg else ''
    if first_line:
        return f"{type(e).__name__}: {first_line}"
    return f"{type(e).__name__} (no message)"


# ---------------------------------------------------------------------------
# Run-scoped log file naming
# ---------------------------------------------------------------------------
# Every module used to write its debug .log / execution .csv to one fixed
# filename that every run appended to forever, making it impossible to tell
# one run's results apart from another's without diffing timestamps inside
# the file. These two helpers give each run's log files a unique, sortable
# name (a start-of-run timestamp baked into the filename) while keeping
# read/verify code working against old, pre-existing fixed-name log files
# via a fallback lookup.

def new_run_id() -> str:
    """Return a filesystem-safe timestamp identifying a single run, e.g.
    '20260814_153012'. Generate this ONCE at the start of a run and reuse it
    for every log file that run writes, so multiple writes within the same
    run keep landing in the same file while separate runs never collide."""
    return datetime.datetime.now().strftime('%Y%m%d_%H%M%S')


def find_latest_run_log(directory: str, prefix: str, suffix: str) -> str | None:
    """Find the most recently modified run-scoped log file in *directory*
    matching '{prefix}_*{suffix}' (e.g. prefix='automation_execution_log',
    suffix='.csv' matches 'automation_execution_log_20260814_153012.csv').

    Falls back to the old fixed-name file '{prefix}{suffix}' if no
    timestamped file exists yet (backward compatibility with logs written
    before per-run naming existed). Returns None if neither is found."""
    import glob
    directory = directory or '.'
    candidates = glob.glob(os.path.join(directory, f'{prefix}_*{suffix}'))
    if candidates:
        return max(candidates, key=os.path.getmtime)
    legacy = os.path.join(directory, f'{prefix}{suffix}')
    return legacy if os.path.isfile(legacy) else None


def is_network_error(e: Exception | None) -> bool:
    """Return True if an exception represents a network disconnection, DNS failure, or socket outage."""
    if e is None:
        return False
    msg = str(e).lower()
    net_indicators = [
        "err_internet_disconnected",
        "err_name_not_resolved",
        "err_connection_refused",
        "err_connection_timed_out",
        "err_connection_reset",
        "err_address_unreachable",
        "err_network_changed",
        "maxretryerror",
        "newconnectionerror",
        "connection refused",
        "failed to establish a new connection",
        "remotedisconnected",
        "connectionreseterror",
        "connectionrefusederror",
        "network is unreachable",
        "no route to host",
        "temporary failure in name resolution",
        "getaddrinfo failed",
        "disconnected",
    ]
    return any(ind in msg for ind in net_indicators)
