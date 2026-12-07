import json
import logging
import os
import re
import sys
from typing import Any, Dict, List, Optional
from urllib.parse import urlparse
import requests

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S"
)
logger = logging.getLogger("source_sync")

CONFIG_PATH = "config/apps.json"
SOURCE_METADATA_PATH = "config/source.json"
MIRROR_CONFIG_PATH = "config/mirrors.json"
OUTPUT_SOURCE_PATH = "source.json"

RAW_GITHUB_HOSTS = {"raw.githubusercontent.com", "raw.github.com"}
PROBE_TIMEOUT = (5, 15)

def get_headers() -> Dict[str, str]:
    headers = {
        "Accept": "application/vnd.github+json",
        "User-Agent": "SideStore-Sync-Bot"
    }
    token = os.getenv("GITHUB_TOKEN")
    if token:
        headers["Authorization"] = f"Bearer {token}"
    return headers

def load_mirrors() -> List[str]:
    if not os.path.exists(MIRROR_CONFIG_PATH):
        logger.warning("Mirror config not found: %s; GitHub URLs will not be mirrored.", MIRROR_CONFIG_PATH)
        return []

    try:
        with open(MIRROR_CONFIG_PATH, "r", encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, json.JSONDecodeError) as e:
        logger.warning("Failed to load mirror config %s: %s; GitHub URLs will not be mirrored.", MIRROR_CONFIG_PATH, e)
        return []

    raw_mirrors = data.get("mirrors", []) if isinstance(data, dict) else data
    mirrors: List[str] = []
    for mirror in raw_mirrors:
        if not isinstance(mirror, str) or not mirror.startswith(("http://", "https://")):
            logger.warning("Ignoring invalid mirror prefix: %r", mirror)
            continue
        mirrors.append(mirror if mirror.endswith("/") else f"{mirror}/")
    return mirrors

def is_mirror_available(prefix: str, original_url: str) -> bool:
    probe_url = f"{prefix}{original_url}"
    try:
        with requests.get(
            probe_url,
            headers={"User-Agent": "SideStore-Sync-Bot", "Range": "bytes=0-0"},
            stream=True,
            allow_redirects=True,
            timeout=PROBE_TIMEOUT
        ) as resp:
            if resp.status_code in (200, 206) and next(resp.iter_content(1), b""):
                return True
    except requests.RequestException as e:
        logger.debug("Range probe failed for %s: %s", probe_url, e)

    # Some mirrors reject ranged GET probes; fall back to a HEAD request.
    try:
        resp = requests.head(
            probe_url,
            headers={"User-Agent": "SideStore-Sync-Bot"},
            allow_redirects=True,
            timeout=PROBE_TIMEOUT
        )
        return resp.status_code in (200, 206)
    except requests.RequestException as e:
        logger.debug("HEAD probe failed for %s: %s", probe_url, e)
        return False

def select_mirror(mirrors: List[str], sample_url: Optional[str], kind: str) -> Optional[str]:
    if not mirrors or not sample_url:
        logger.warning("No %s sample URL available; keeping original GitHub URLs.", kind)
        return None

    for prefix in mirrors:
        if is_mirror_available(prefix, sample_url):
            logger.info("Selected %s mirror: %s", kind, prefix)
            return prefix
        logger.warning("%s mirror unavailable: %s", kind.capitalize(), prefix)

    logger.warning("All %s mirrors unavailable; falling back to original GitHub URLs.", kind)
    return None

def is_raw_github_url(url: Optional[str]) -> bool:
    if not url:
        return False
    parsed = urlparse(url)
    return parsed.scheme in ("http", "https") and parsed.netloc.lower() in RAW_GITHUB_HOSTS

def is_release_github_url(url: Optional[str]) -> bool:
    if not url:
        return False
    parsed = urlparse(url)
    return (
        parsed.scheme in ("http", "https")
        and parsed.netloc.lower() == "github.com"
        and "/releases/download/" in parsed.path
    )

def mirror_raw_url(url: Optional[str], prefix: Optional[str]) -> Optional[str]:
    if prefix and is_raw_github_url(url):
        return f"{prefix}{url}"
    return url

def mirror_release_url(url: Optional[str], prefix: Optional[str]) -> Optional[str]:
    if prefix and is_release_github_url(url):
        return f"{prefix}{url}"
    return url

def apply_mirrors(
    source_metadata: Dict[str, Any],
    apps_data: List[Dict[str, Any]],
    mirrors: List[str]
) -> None:
    raw_sample = next(
        (
            url
            for url in [source_metadata.get("iconURL")] + [app.get("iconURL") for app in apps_data]
            if is_raw_github_url(url)
        ),
        None
    )
    release_sample = next(
        (
            url
            for app in apps_data
            for url in [app.get("downloadURL")] + [v.get("downloadURL") for v in app.get("versions", [])]
            if is_release_github_url(url)
        ),
        None
    )

    raw_prefix = select_mirror(mirrors, raw_sample, "raw")
    release_prefix = select_mirror(mirrors, release_sample, "release")

    if raw_prefix:
        source_metadata["iconURL"] = mirror_raw_url(source_metadata.get("iconURL"), raw_prefix)
        for app in apps_data:
            app["iconURL"] = mirror_raw_url(app.get("iconURL"), raw_prefix)

    if release_prefix:
        for app in apps_data:
            app["downloadURL"] = mirror_release_url(app.get("downloadURL"), release_prefix)
            for version in app.get("versions", []):
                version["downloadURL"] = mirror_release_url(version.get("downloadURL"), release_prefix)

def extract_app_version(tag_name: str, asset_name: str, custom_pattern: Optional[str] = None) -> str:
    if custom_pattern:
        match = re.search(custom_pattern, tag_name) or re.search(custom_pattern, asset_name)
        if match:
            return match.group(1) if match.groups() else match.group(0)

    # SideStore matches version against CFBundleShortVersionString in the IPA Info.plist.
    # Match standard major.minor or major.minor.patch version from asset filename or tag
    match_asset = re.search(r"(\d+\.\d+(?:\.\d+)?)", asset_name)
    if match_asset:
        return match_asset.group(1)

    match_tag = re.search(r"(\d+\.\d+(?:\.\d+)?)", tag_name)
    if match_tag:
        return match_tag.group(1)

    cleaned = tag_name.strip()
    cleaned = re.sub(r"^[vV]", "", cleaned)
    cleaned = re.sub(r"[\(\)]", "", cleaned)
    return cleaned

def sanitize_text(text: str) -> str:
    if not text:
        return ""
    emoji_pattern = re.compile(r"[\U00010000-\U0010FFFF\u2600-\u26FF\u2700-\u27BF]", flags=re.UNICODE)
    cleaned = emoji_pattern.sub("", text)
    cleaned = cleaned.strip()
    if len(cleaned) > 800:
        cleaned = cleaned[:800] + "..."
    return cleaned

def fetch_releases(repo: str) -> List[Dict[str, Any]]:
    url = f"https://api.github.com/repos/{repo}/releases?per_page=15"
    resp = requests.get(url, headers=get_headers(), timeout=30)
    if resp.status_code == 200:
        return resp.json()

    url_latest = f"https://api.github.com/repos/{repo}/releases/latest"
    resp_latest = requests.get(url_latest, headers=get_headers(), timeout=30)
    if resp_latest.status_code == 200:
        return [resp_latest.json()]

    resp.raise_for_status()
    return []

def find_matching_asset(release: Dict[str, Any], pattern_str: str) -> Optional[Dict[str, Any]]:
    pattern = re.compile(pattern_str, re.IGNORECASE)
    for asset in release.get("assets", []):
        if pattern.search(asset.get("name", "")):
            return asset
    return None

def process_app(app_conf: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    name = app_conf["name"]
    repo = app_conf["repo"]
    pattern_str = app_conf.get("assetPattern", r".*\.ipa$")
    custom_ver_pattern = app_conf.get("versionPattern")
    min_os_version = app_conf.get("minOSVersion")
    logger.info("Synchronizing app: %s (Repo: %s)", name, repo)

    try:
        releases = fetch_releases(repo)
        if not releases:
            logger.warning("No releases found for %s (%s).", name, repo)
            return None

        target_release = None
        target_asset = None
        latest_version = ""
        seen_versions = set()
        valid_versions = []

        for rel in releases:
            if rel.get("draft"):
                continue
            asset = find_matching_asset(rel, pattern_str)
            if asset:
                ver_str = extract_app_version(rel.get("tag_name", "1.0.0"), asset.get("name", ""), custom_ver_pattern)

                if not target_release:
                    target_release = rel
                    target_asset = asset
                    latest_version = ver_str

                # Deduplicate version entries to prevent SideStore duplicate version errors
                if ver_str in seen_versions:
                    continue
                seen_versions.add(ver_str)

                ver_date = rel.get("published_at") or rel.get("created_at") or ""
                ver_desc = sanitize_text(rel.get("body") or "")

                version_entry: Dict[str, Any] = {
                    "version": ver_str,
                    "date": ver_date,
                    "downloadURL": asset["browser_download_url"],
                    "size": asset.get("size", 0),
                    "localizedDescription": ver_desc
                }
                if min_os_version:
                    version_entry["minOSVersion"] = min_os_version
                valid_versions.append(version_entry)

        if not target_release or not target_asset:
            logger.warning("No matching .ipa asset found for %s (%s).", name, repo)
            return None

        latest_date = target_release.get("published_at") or target_release.get("created_at") or ""
        latest_desc = sanitize_text(target_release.get("body") or "")

        app_data: Dict[str, Any] = {
            "name": name,
            "bundleIdentifier": app_conf["bundleIdentifier"],
            "developerName": app_conf.get("developerName", repo.split("/")[0]),
            "subtitle": app_conf.get("subtitle", ""),
            "version": latest_version,
            "versionDate": latest_date,
            "versionDescription": latest_desc,
            "downloadURL": target_asset["browser_download_url"],
            "localizedDescription": app_conf.get("localizedDescription", ""),
            "iconURL": app_conf.get("iconURL", ""),
            "tintColor": app_conf.get("tintColor", "007AFF"),
            "size": target_asset.get("size", 0),
            "versions": valid_versions[:5]
        }
        if min_os_version:
            app_data["minOSVersion"] = min_os_version
        if app_conf.get("appPermissions"):
            app_data["appPermissions"] = app_conf["appPermissions"]

        logger.info("Successfully fetched %s version %s (%s)", name, latest_version, target_asset["name"])
        return app_data

    except Exception as e:
        logger.error("Failed to parse %s (%s): %s", name, repo, e)
        return None

def main():
    for config_path in (CONFIG_PATH, SOURCE_METADATA_PATH):
        if not os.path.exists(config_path):
            logger.error("Config file not found: %s", config_path)
            sys.exit(1)

    with open(CONFIG_PATH, "r", encoding="utf-8") as f:
        app_configs = json.load(f)

    with open(SOURCE_METADATA_PATH, "r", encoding="utf-8") as f:
        source_metadata = json.load(f)

    apps_data = []
    for conf in app_configs:
        app_result = process_app(conf)
        if app_result:
            apps_data.append(app_result)

    apply_mirrors(source_metadata, apps_data, load_mirrors())

    final_source = {
        **source_metadata,
        "apps": apps_data,
        "news": []
    }

    with open(OUTPUT_SOURCE_PATH, "w", encoding="utf-8") as f:
        json.dump(final_source, f, ensure_ascii=False, indent=2)

    logger.info("Successfully generated %s containing %d apps.", OUTPUT_SOURCE_PATH, len(apps_data))

if __name__ == "__main__":
    main()
