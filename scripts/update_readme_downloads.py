#!/usr/bin/env python3
"""Refresh README download buttons from published GitHub Release assets.

Every button links straight to the installation file (``browser_download_url``),
never to a release page, so one click starts the download. Drafts are ignored;
prereleases count because the products currently ship previews only.

Based on the shared family updater. KiraBridge selects the newest completed
download per desktop platform from ``v*`` releases. A ``macos-<version>-<arch>``
release may supply only its architecture's PKG with a matching checksum file. Its Debian
server track (``linux-*`` tags) shows as ``Debian Server``. ``windows-*`` tags stay unused.
Only the block between the AUTO-DOWNLOADS markers in README.md / README.de.md
and the generated ``assets/readme/download-<platform>.svg`` buttons are
touched. Other ``download-*.svg`` files are never removed.

Before anything is written, every chosen asset is confirmed through the
Releases API and, for public repositories, the download URL itself must answer.
If a check fails, nothing is changed and the script exits non-zero.

Usage:
  update_readme_downloads.py             refresh files in the current checkout
  update_readme_downloads.py --dry-run   print the chosen downloads, write nothing
  update_readme_downloads.py --self-test check the platform rules, no network
Environment: GITHUB_REPOSITORY (owner/name) and GITHUB_TOKEN or GH_TOKEN.
"""

import json
import os
import re
import sys
import tempfile
import time
import tomllib
import urllib.error
import urllib.request
from html import escape
from pathlib import Path
from urllib.parse import quote

TOOL_VERSION = "2.3.0"
START, END = "<!-- AUTO-DOWNLOADS:START -->", "<!-- AUTO-DOWNLOADS:END -->"
BUTTON_DIR = Path("assets/readme")
API = "https://api.github.com"

# Brand colours as taken from the approved product icons / brand READMEs
# (same values as the shared product header catalog).
BRAND = {
    "kirabridge": "#fc63ad",
    "threaddesk": "#b99cff",
    "4allpass": "#6be4f2",
    "tollgate": "#e77745",
    "agentauthority": "#3b78fc",
    "agent-authority-lab": "#3b78fc",
    "blockdesign": "#ebc33f",
}

# Display order of the buttons. "Debian Server" is filled only from linux-* tags.
ORDER = ["macOS Apple Silicon", "macOS Intel", "Windows", "Linux Desktop", "Debian Server"]

PACKAGE = re.compile(r"\.(?:dmg|pkg|exe|msi|appimage|deb|rpm|zip|tar\.gz)$", re.IGNORECASE)
NOT_PACKAGE = re.compile(
    r"(?:checksum|sha256|sha512|sbom|manifest|symbols|debug|notices|evidence|"
    r"source|\.sig$|\.asc$|\.whl$|-review|build-only|historical-)",
    re.IGNORECASE,
)
WINDOWS = re.compile(r"(?:windows|win32|win64|win11|\.exe$|\.msi$)", re.IGNORECASE)
LINUX = re.compile(r"(?:linux|ubuntu|debian|\.appimage$|\.deb$|\.rpm$)", re.IGNORECASE)
MAC = re.compile(r"(?:mac|darwin|osx|apple|intel|\.dmg$|\.pkg$)", re.IGNORECASE)
ARM = re.compile(r"(?:arm64|aarch64|apple.?silicon)", re.IGNORECASE)
UNIVERSAL = re.compile(r"universal", re.IGNORECASE)
# Match the release version grammar in kirabridge.release_versions in isolated Python.
MAC_TAG = re.compile(r"macos-([0-9]+\.[0-9]+\.[0-9]+(?:(?:a|b|rc)[0-9]+)?)-(intel|arm64)")
MAC_PACKAGES = {
    "intel": ("macOS Intel", "KiraBridge-macOS-Intel.pkg"),
    "arm64": ("macOS Apple Silicon", "KiraBridge-macOS-AppleSilicon.pkg"),
}


def slug(label):
    return re.sub(r"[^a-z0-9]+", "-", label.lower()).strip("-")


MANAGED = {f"download-{slug(label)}.svg" for label in ORDER} | {
    "download-debian-remote.svg",
    "download-linux.svg",
}


def platforms(name):
    """Platforms an asset can be offered for (empty when unclear)."""
    if not PACKAGE.search(name) or NOT_PACKAGE.search(name):
        return []
    if WINDOWS.search(name):
        return ["Windows"]
    if LINUX.search(name):
        return ["Linux Desktop"]
    if MAC.search(name):
        if UNIVERSAL.search(name):
            return ["macOS Apple Silicon", "macOS Intel"]
        if ARM.search(name):
            return ["macOS Apple Silicon"]
        # x64 / x86_64 / intel builds, and the historical un-suffixed mac build.
        return ["macOS Intel"]
    return []


def preference(name):
    """Higher is better inside one release: real installers before archives."""
    lowered = name.lower()
    score = 0
    if re.search(r"(?:installer|setup)", lowered):
        score += 4
    if re.search(r"\.(?:dmg|pkg|exe|msi|appimage|deb|rpm)$", lowered):
        score += 3
    if lowered.endswith(".zip"):
        score += 1
    return score


def version_of(tag):
    if mac := MAC_TAG.fullmatch(tag):
        return mac[1]
    return re.sub(r"^(?:[a-z]+-)?v?", "", tag, flags=re.IGNORECASE) or tag


def button_svg(label, version, color):
    label, version = escape(label), escape(version[:28])
    return (
        '<svg xmlns="http://www.w3.org/2000/svg" width="190" height="52" '
        f'viewBox="0 0 190 52" role="img" aria-label="Download {label} {version}">'
        f"<title>Download {label} {version}</title>"
        f'<rect x="1" y="1" width="188" height="50" rx="10" fill="{color}"/>'
        '<path d="M24 14v14m-6-6 6 6 6-6M17 34h14" fill="none" stroke="#14161b" '
        'stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round"/>'
        '<text x="110" y="23" text-anchor="middle" font-family="Arial,Helvetica,sans-serif" '
        f'font-size="14" font-weight="700" fill="#14161b">{label}</text>'
        '<text x="110" y="39" text-anchor="middle" font-family="Arial,Helvetica,sans-serif" '
        f'font-size="11" fill="#14161b">{version}</text></svg>\n'
    )


def lane(tag):
    """desktop = unprefixed v*; remote = linux-*; windows-* is ignored."""
    name = (tag or "").lower()
    if name.startswith("linux-"):
        return "remote"
    if name.startswith("windows-"):
        return None
    return "desktop" if name.startswith("v") else None


def published(releases):
    return sorted(
        (r for r in releases if not r.get("draft") and r.get("published_at")),
        key=lambda r: r["published_at"],
        reverse=True,
    )


def installer_labels(release):
    labels = []
    for asset in release.get("assets", []):
        if asset.get("state") == "uploaded":
            labels.extend(platforms(asset.get("name", "")))
    return labels


def pick_from(release, *, require_size=False):
    best = {}
    for asset in release.get("assets", []):
        name = asset.get("name", "")
        if asset.get("state") != "uploaded" or (require_size and not asset.get("size")):
            continue
        for label in platforms(name):
            if label not in best or preference(name) > preference(best[label]["name"]):
                best[label] = asset
    return {label: (release["tag_name"], asset) for label, asset in best.items()}


def newest_lane(releases, wanted, required=None):
    for release in published(releases):
        if lane(release["tag_name"]) != wanted:
            continue
        labels = installer_labels(release)
        if not labels:
            continue
        if required and required not in labels:
            continue
        return release
    return None


def mac_package(release):
    """Only the exact PKG and checksum for the architecture named by this release."""
    if not (match := MAC_TAG.fullmatch(release["tag_name"])):
        return None
    label, package = MAC_PACKAGES[match[2]]
    pair = {}
    for asset in release.get("assets", []):
        name = asset.get("name")
        if name not in (package, package + ".sha256"):
            continue
        size = asset.get("size")
        if name in pair or asset.get("state") != "uploaded" or type(size) is not int or size <= 0:
            return None
        pair[name] = asset
    if len(pair) == 2:
        return label, pair[package], pair[package + ".sha256"]
    return None


def choose(releases, *, repo=""):
    """Choose Desktop downloads and the independent linux-* Debian Server."""
    chosen = {}
    if repo.lower() == "landjunge/kirabridge":
        for release in published(releases):
            if lane(release["tag_name"]) == "desktop":
                # Preserve historical v* DMGs. Only architecture-tagged releases supply PKGs.
                legacy = [
                    asset
                    for asset in release.get("assets", [])
                    if not asset.get("name", "").lower().endswith(".pkg")
                ]
                for label, item in pick_from(
                    {**release, "assets": legacy}, require_size=True
                ).items():
                    chosen.setdefault(label, item)
            elif pair := mac_package(release):
                chosen.setdefault(pair[0], (release["tag_name"], pair[1]))
    else:
        desktop = newest_lane(releases, "desktop")
        if desktop:
            chosen.update(pick_from(desktop))
    remote = newest_lane(releases, "remote", required="Linux Desktop")
    if remote:
        linux = pick_from(remote).get("Linux Desktop")
        if linux:
            chosen["Debian Server"] = linux
    return chosen


# --- network -----------------------------------------------------------------


def _token():
    token = os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN")
    if not token:
        raise SystemExit("GITHUB_TOKEN or GH_TOKEN is required")
    return token


def api(path):
    """GET a GitHub API path with three attempts for transient failures."""
    headers = {
        "Accept": "application/vnd.github+json",
        "Authorization": f"Bearer {_token()}",
        "X-GitHub-Api-Version": "2022-11-28",
        "User-Agent": "readme-downloads",
    }
    for attempt in range(3):
        try:
            request = urllib.request.Request(API + path, headers=headers)
            with urllib.request.urlopen(request, timeout=25) as response:
                return json.load(response)
        except urllib.error.HTTPError as exc:
            if exc.code < 500 and exc.code != 429:
                raise
            error = exc
        except (urllib.error.URLError, TimeoutError) as exc:
            error = exc
        time.sleep(5 * (attempt + 1))
    raise SystemExit(f"GitHub API {path} failed after 3 attempts: {error}")


def all_releases(repo):
    releases, page = [], 1
    while True:
        batch = api(f"/repos/{repo}/releases?per_page=100&page={page}")
        releases.extend(batch)
        if len(batch) < 100:
            return releases
        page += 1


def include_current_release(repo, releases, source_version):
    """The direct tag endpoint can see a publication before the bulk index."""
    if repo.lower() != "landjunge/kirabridge" or not source_version:
        return releases
    for tag in (f"v{source_version}", *(f"macos-{source_version}-{a}" for a in MAC_PACKAGES)):
        try:
            current = api(f"/repos/{repo}/releases/tags/{quote(tag, safe='')}")
        except urllib.error.HTTPError as error:
            if error.code == 404:
                continue
            raise
        if current.get("tag_name") == tag and published([current]):
            releases = [release for release in releases if release["tag_name"] != tag] + [current]
    return releases


def public_download_ok(url):
    """A public download URL must answer (GitHub redirects to its file CDN)."""
    request = urllib.request.Request(url, method="HEAD", headers={"User-Agent": "readme-downloads"})
    for attempt in range(3):
        try:
            with urllib.request.urlopen(request, timeout=25) as response:
                return response.status == 200
        except urllib.error.HTTPError as exc:
            if exc.code < 500:
                return False
        except (urllib.error.URLError, TimeoutError):
            pass
        time.sleep(5 * (attempt + 1))
    return False


def verify(repo, private, chosen, releases=()):
    """Return a list of problems; empty means every link may be published."""
    problems = []
    checks = dict(chosen)
    if repo.lower() == "landjunge/kirabridge":
        for label, (tag, pkg) in chosen.items():
            if not MAC_TAG.fullmatch(tag):
                continue
            release = next((r for r in published(releases) if r["tag_name"] == tag), None)
            pair = mac_package(release) if release else None
            if not pair or pair[:2] != (label, pkg):
                return [f"{label}: missing or changed installer and checksum pair"]
            checks[f"{label} checksum"] = (tag, pair[2])
    for label, (tag, asset) in checks.items():
        mac = repo.lower() == "landjunge/kirabridge" and MAC_TAG.fullmatch(tag)
        if mac and asset.get("browser_download_url") != (
            f"https://github.com/landjunge/KiraBridge/releases/download/{tag}/{asset['name']}"
        ):
            problems.append(f"{label}: unexpected release download URL")
            continue
        current = api(f"/repos/{repo}/releases/assets/{asset['id']}")
        if current.get("state") != "uploaded" or not current.get("size"):
            problems.append(f"{label}: asset {asset['name']} is not a complete upload")
            continue
        if current.get("browser_download_url") != asset["browser_download_url"] or (
            mac and any(current.get(key) != asset.get(key) for key in ("name", "size", "digest"))
        ):
            problems.append(f"{label}: asset {asset['name']} changed while checking")
            continue
        if (mac or not private) and not public_download_ok(asset["browser_download_url"]):
            problems.append(f"{label}: {asset['browser_download_url']} does not answer")
    return problems


# --- output ------------------------------------------------------------------


def placeholder_svg(label):
    """Non-clickable, bilingual placeholder for a platform without a verified installer."""
    label = escape(label)
    return (
        '<svg xmlns="http://www.w3.org/2000/svg" width="190" height="52" '
        'viewBox="0 0 190 52" role="img" '
        f'aria-label="{label}: In Vorbereitung / Coming soon">'
        f"<title>{label}: In Vorbereitung / Coming soon</title>"
        '<rect x="1" y="1" width="188" height="50" rx="10" '
        'fill="#555b64" stroke="#858b94"/>'
        f'<text x="95" y="23" text-anchor="middle" font-family="Arial,Helvetica,sans-serif" '
        f'font-size="13" font-weight="700" fill="#ffffff">{label}</text>'
        '<text x="95" y="39" text-anchor="middle" font-family="Arial,Helvetica,sans-serif" '
        'font-size="10" fill="#ffffff">In Vorbereitung / Coming soon</text></svg>\n'
    )


def render(repo, chosen):
    """Five visible platform fields; only verified packages get clickable links."""
    color = BRAND[repo.split("/")[-1].lower()]
    buttons, links = {}, []
    for label in ORDER:
        path = BUTTON_DIR / f"download-{slug(label)}.svg"
        if label not in chosen:
            buttons[path] = placeholder_svg(label)
            links.append(
                f'<img src="{path.as_posix()}" '
                f'alt="{escape(label)}: In Vorbereitung / Coming soon" '
                'width="190" height="52">'
            )
            continue
        tag, asset = chosen[label]
        version = version_of(tag)
        title = f"{asset['name']} herunterladen / download"
        suffix = Path(asset["name"]).suffix.lower()
        if (
            repo.lower() == "landjunge/kirabridge"
            and label.startswith("macOS ")
            and suffix in {".pkg", ".dmg"}
        ):
            version += " · " + suffix[1:].upper()
            title = f"{label} {version} — {title}"
        buttons[path] = button_svg(label, version, color)
        url = escape(asset["browser_download_url"], quote=True)
        title = escape(title, quote=True)
        alt = escape(f"Download {label} {version}", quote=True)
        links.append(
            f'<a href="{url}" title="{title}"><img src="{path.as_posix()}" '
            f'alt="{alt}" width="190" height="52"></a>'
        )
    block = '<p align="center">\n  ' + "\n  &nbsp;\n  ".join(links) + "\n</p>"
    return buttons, block


def replace_block(text, block, page):
    if text.count(START) != 1 or text.count(END) != 1 or text.index(START) > text.index(END):
        raise SystemExit(f"{page} needs exactly one AUTO-DOWNLOADS START/END marker pair")
    head, rest = text.split(START, 1)
    tail = rest.split(END, 1)[1]
    return head + START + "\n" + block + "\n" + END + tail


def write(buttons, block):
    pages = [p for p in (Path("README.md"), Path("README.de.md")) if p.exists()]
    if not pages:
        raise SystemExit("No README.md in the current directory")
    # Validate every page before touching any file.
    updated = {page: replace_block(page.read_text(encoding="utf-8"), block, page) for page in pages}
    BUTTON_DIR.mkdir(parents=True, exist_ok=True)
    for path, svg in buttons.items():
        if not path.exists() or path.read_text(encoding="utf-8") != svg:
            path.write_text(svg, encoding="utf-8")
    for name in MANAGED - {p.name for p in buttons}:
        (BUTTON_DIR / name).unlink(missing_ok=True)
    for page, text in updated.items():
        if page.read_text(encoding="utf-8") != text:
            page.write_text(text, encoding="utf-8")


def summary(lines):
    target = os.environ.get("GITHUB_STEP_SUMMARY")
    if target:
        with open(target, "a", encoding="utf-8") as handle:
            handle.write("\n".join(lines) + "\n")


def release_notes(chosen, source_version):
    """Report source and public installers independently, without changing selection."""
    notes = []
    if source_version:
        notes.append(f"Source version: `{source_version}`.")
    missing = [label for label in ORDER if label not in chosen]
    if missing:
        notes.append("No eligible published installer: " + ", ".join(missing) + ".")
    different = [
        label
        for label in ORDER
        if label in chosen and source_version and version_of(chosen[label][0]) != source_version
    ]
    if different:
        notes.append("Published version differs from source: " + ", ".join(different) + ".")
    return notes


def self_test():
    cases = {
        "4AllPass_0.1.2-rc.2_aarch64.dmg": ["macOS Apple Silicon"],
        "4AllPass_0.1.2-rc.2_x64.dmg": ["macOS Intel"],
        "4AllPass_0.1.2-rc.2_x64-setup.exe": ["Windows"],
        "4AllPass_0.1.2-rc.2_amd64.AppImage": ["Linux Desktop"],
        "ThreadDesk-macOS-AppleSilicon.dmg": ["macOS Apple Silicon"],
        "ThreadDesk-macOS.dmg": ["macOS Intel"],
        "ThreadDesk-Windows.exe": ["Windows"],
        "KiraBridge-0.8.0rc36-Intel-Installer.zip": ["macOS Intel"],
        "KiraBridge-0.8.0rc37.dev1-Windows-Dev-Kit.zip": ["Windows"],
        "KiraBridge-0.8.0rc83-Windows-x86_64-Standalone.zip": ["Windows"],
        "KiraBridge-0.8.0rc83-Windows-x86_64-Standalone.zip.sha256": [],
        "KiraBridge-0.8.0rc83-Windows-Source.zip": [],
        "KiraBridge-0.8.0rc41-Linux-x86_64.tar.gz": ["Linux Desktop"],
        "App-universal.dmg": ["macOS Apple Silicon", "macOS Intel"],
        "SHA256SUMS": [],
        "third-party-notices-macOS.zip": [],
        "KiraBridge-0.8.0rc41-source.tar.gz": [],
        "historical-1-KiraBridge-macos.tar.gz": [],
        "kirabridge-0.8.0rc41-py3-none-any.whl": [],
        "4AllPass_0.1.2-rc.2_x64.dmg.sha256": [],
    }
    failed = [f"{n}: {platforms(n)} != {want}" for n, want in cases.items() if platforms(n) != want]
    releases = [
        {
            "tag_name": "v0.8.0rc2",
            "draft": False,
            "published_at": "2026-02-01",
            "assets": [{"name": "X-0.8.0rc2-Linux.tar.gz", "state": "uploaded"}],
        },
        {
            "tag_name": "v0.8.0rc1",
            "draft": False,
            "published_at": "2026-01-01",
            "assets": [
                {"name": "X-0.8.0rc1-Windows.zip", "state": "uploaded"},
                {"name": "X-0.8.0rc1-Linux.tar.gz", "state": "uploaded"},
            ],
        },
        {
            "tag_name": "v0.7.9",
            "draft": False,
            "published_at": "2025-12-01",
            "assets": [{"name": "X-0.7.9.dmg", "state": "uploaded"}],
        },
        {
            "tag_name": "v0.8.0rc3",
            "draft": True,
            "published_at": "2026-03-01",
            "assets": [{"name": "X-0.8.0rc3.dmg", "state": "uploaded"}],
        },
    ]
    picked = {label: tag for label, (tag, _) in choose(releases).items()}
    if picked != {"Linux Desktop": "v0.8.0rc2"}:
        failed.append(f"choose-desktop: {picked}")
    dual = [
        {
            "tag_name": "v0.8.0rc49",
            "draft": False,
            "published_at": "2026-11-12",
            "assets": [
                {
                    "name": "KiraBridge-macos.tar.gz",
                    "state": "uploaded",
                    "browser_download_url": "https://example.test/macos.tar.gz",
                }
            ],
        },
        {
            "tag_name": "linux-v0.8.0rc41",
            "draft": False,
            "published_at": "2026-11-07",
            "assets": [
                {
                    "name": "KiraBridge-0.8.0rc41-Linux-x86_64.tar.gz",
                    "state": "uploaded",
                    "browser_download_url": "https://example.test/debian.tar.gz",
                }
            ],
        },
        {
            "tag_name": "linux-v0.8.0rc40",
            "draft": False,
            "published_at": "2026-11-01",
            "assets": [{"name": "KiraBridge-0.8.0rc40-Linux-x86_64.tar.gz", "state": "uploaded"}],
        },
        {
            "tag_name": "windows-v0.8.0rc37.dev1",
            "draft": False,
            "published_at": "2026-11-13",
            "assets": [{"name": "KiraBridge-Windows.zip", "state": "uploaded"}],
        },
    ]
    picked = {label: tag for label, (tag, _) in choose(dual).items()}
    if picked != {"macOS Intel": "v0.8.0rc49", "Debian Server": "linux-v0.8.0rc41"}:
        failed.append(f"choose-lanes: {picked}")
    split = [
        {
            "tag_name": tag,
            "published_at": date,
            "assets": [
                {
                    "name": name,
                    "state": "uploaded",
                    "size": size,
                    "browser_download_url": f"https://example.test/{tag}/{name}",
                }
                for name, size in assets
            ],
        }
        for tag, date, assets in (
            (
                "v0.8.0rc84",
                "2026-12-02",
                [("KiraBridge-macos.tar.gz", 10), ("KiraBridge-rc84-Windows.zip", 0)],
            ),
            ("v0.8.0rc83", "2026-12-01", [("KiraBridge-rc83-Windows.zip", 10)]),
            ("linux-v0.8.0rc83", "2026-12-01", [("KiraBridge-rc83-Linux-x86_64.tar.gz", 10)]),
            ("windows-v0.8.0rc85", "2026-12-03", [("KiraBridge-rc85-Windows.zip", 10)]),
        )
    ]
    paired = choose(split, repo="landjunge/KiraBridge")
    if {label: tag for label, (tag, _) in paired.items()} != {
        "macOS Intel": "v0.8.0rc84",
        "Windows": "v0.8.0rc83",
        "Debian Server": "linux-v0.8.0rc83",
    }:
        failed.append(f"choose-split-platforms: {paired}")
    buttons, block = render("landjunge/KiraBridge", paired)
    if (
        block.count("<a href=") != 3
        or "https://example.test/v0.8.0rc83/KiraBridge-rc83-Windows.zip" not in block
        or "Download Windows 0.8.0rc83" not in buttons[BUTTON_DIR / "download-windows.svg"]
    ):
        failed.append("split Windows link or version label does not reflect the installed asset")
    kb = "landjunge/KiraBridge"
    tag = "macos-0.8.0rc111-intel"
    base = f"https://github.com/{kb}/releases/download"
    pkg, checksum, archive, windows = [
        {
            "id": index,
            "name": name,
            "size": size,
            "state": "uploaded",
            "browser_download_url": f"{base}/{tag}/{name}",
        }
        for index, (name, size) in enumerate(
            (
                ("KiraBridge-macOS-Intel.pkg", 27_661_533),
                ("KiraBridge-macOS-Intel.pkg.sha256", 93),
                ("KiraBridge-macos.tar.gz", 26_980_459),
                ("KiraBridge-Windows.zip", 10),
            ),
            1,
        )
    ]
    intel = {
        "tag_name": tag,
        "prerelease": True,
        "draft": False,
        "published_at": "2026-12-30",
        "assets": [archive, pkg, checksum, windows],
    }
    expected = {**paired, "macOS Intel": (tag, pkg)}
    if choose([*split, intel], repo=kb) != expected:
        failed.append("Intel-only release failed to upgrade just the Mac button")
    arm_tag = "macos-0.8.0rc111-arm64"
    arm_pkg, arm_sum = [
        {
            **asset,
            "id": asset["id"] + 4,
            "name": asset["name"].replace("Intel", "AppleSilicon"),
            "browser_download_url": asset["browser_download_url"]
            .replace(tag, arm_tag)
            .replace("Intel", "AppleSilicon"),
        }
        for asset in (pkg, checksum)
    ]
    arm = {**intel, "tag_name": arm_tag, "assets": [arm_pkg, arm_sum]}
    both = {**expected, "macOS Apple Silicon": (arm_tag, arm_pkg)}
    if choose([*split, intel, arm], repo=kb) != both:
        failed.append("published Mac installers did not stay on their own architecture")
    if choose([{**arm, "assets": [arm_pkg, checksum]}, *split], repo=kb) != paired:
        failed.append("Intel checksum enabled an Apple Silicon package")
    if choose([intel, arm, *split], repo="landjunge/ThreadDesk") != choose(split):
        failed.append("KiraBridge-only release affected another product")
    mac_buttons, mac_block = render(kb, both)
    for label, asset in (("macOS Intel", pkg), ("macOS Apple Silicon", arm_pkg)):
        text = f"{label} 0.8.0rc111 · PKG"
        svg = mac_buttons[BUTTON_DIR / f"download-{slug(label)}.svg"]
        if (
            f'alt="Download {text}"' not in mac_block
            or f'title="{text} — ' not in mac_block
            or asset["browser_download_url"] not in mac_block
            or f"<title>Download {text}</title>" not in svg
            or ">0.8.0rc111 · PKG</text>" not in svg
        ):
            failed.append(f"{label} package link or version label is incorrect")
    dmg = {
        **pkg,
        "name": "KiraBridge-macOS-Intel.dmg",
        "browser_download_url": "https://example.test/v0.8.0rc84/KiraBridge-macOS-Intel.dmg",
    }
    dmg_sum = {
        **checksum,
        "name": dmg["name"] + ".sha256",
        "browser_download_url": dmg["browser_download_url"] + ".sha256",
    }
    historical = {**split[0], "assets": [archive, pkg, dmg]}
    legacy = choose([historical], repo=kb)
    if legacy["macOS Intel"] != ("v0.8.0rc84", dmg):
        failed.append("historical desktop DMG no longer wins over an archive")
    old_buttons, old_block = render(kb, legacy)
    if (
        'alt="Download macOS Intel 0.8.0rc84 · DMG"' not in old_block
        or 'title="macOS Intel 0.8.0rc84 · DMG — ' not in old_block
        or ">0.8.0rc84 · DMG</text>" not in old_buttons[BUTTON_DIR / "download-macos-intel.svg"]
    ):
        failed.append("historical DMG format missing from button")
    for update in (
        {"draft": True},
        {"published_at": None},
        {"tag_name": "macos-preview-intel"},
        {"tag_name": "macos-0.8.0rc111-arm64"},
        {"assets": [archive]},
        {"assets": [dmg, dmg_sum]},
        {"assets": [pkg]},
        {"assets": [pkg, dmg_sum]},
        {"assets": [pkg, {**checksum, "name": "SHA256SUMS"}]},
        {"assets": [pkg, {**checksum, "state": "starter"}]},
        {"assets": [{**pkg, "size": 0}, checksum]},
        {"assets": [pkg, {**checksum, "size": 0}]},
        {"assets": [{**pkg, "name": "KiraBridge-macOS-AppleSilicon.pkg"}, checksum]},
        {"assets": [pkg, checksum, checksum]},
    ):
        if choose([{**intel, **update}, *split], repo=kb) != paired:
            failed.append(f"ineligible Intel release replaced a working download: {update}")
    later = {**intel, "tag_name": "macos-0.8.1-intel", "published_at": "2027-01-03"}
    if choose([intel, later], repo=kb)["macOS Intel"][0] != later["tag_name"]:
        failed.append("a newer published Intel version did not win")
    current_api, current_public = globals()["api"], globals()["public_download_ok"]
    try:
        indexed = split[1:]
        globals()["api"] = lambda path: split[0] if path.endswith("/tags/v0.8.0rc84") else {}
        visible = include_current_release("landjunge/KiraBridge", indexed, "0.8.0rc84")
        if choose(visible, repo="landjunge/KiraBridge") != paired:
            failed.append("published direct tag did not supplement the delayed release index")
        globals()["api"] = lambda _path: {**split[0], "draft": True}
        if include_current_release("landjunge/KiraBridge", indexed, "0.8.0rc84") != indexed:
            failed.append("a draft from the direct tag endpoint entered the index")

        def missing_tag(path):
            raise urllib.error.HTTPError(path, 404, "Not Found", None, None)

        globals()["api"] = missing_tag
        if include_current_release("landjunge/KiraBridge", indexed, "0.8.0rc85") != indexed:
            failed.append("an unpublished source version replaced the release index")
        tags = {tag: intel, arm_tag: arm}
        globals()["api"] = lambda path: tags.get(path.rsplit("/", 1)[-1]) or missing_tag(path)
        if choose(include_current_release(kb, split, "0.8.0rc111"), repo=kb) != both:
            failed.append("published direct Mac tags did not supplement the release index")
        mac_only = choose([intel, arm], repo=kb)
        uploads = {str(a["id"]): a for a in (pkg, checksum, arm_pkg, arm_sum)}
        globals()["api"] = lambda path: uploads[path.rsplit("/", 1)[-1]]
        checked = set()
        globals()["public_download_ok"] = lambda url: not checked.add(url)
        if verify(kb, True, mac_only, [intel, arm]) or checked != {
            a["browser_download_url"] for a in uploads.values()
        }:
            failed.append("Mac packages and checksums need anonymous download verification")
        for asset in uploads.values():
            globals()["public_download_ok"] = lambda url, a=asset: url != a["browser_download_url"]
            if not verify(kb, False, mac_only, [intel, arm]):
                failed.append(f"missing public file did not stop publication: {asset['name']}")
        globals()["public_download_ok"] = lambda url: True
        uploads["2"] = {**checksum, "size": 0}
        if not verify(kb, True, mac_only, [intel, arm]):
            failed.append("changed Intel checksum did not stop publication")
    finally:
        globals()["api"] = current_api
        globals()["public_download_ok"] = current_public
    if version_of("linux-v0.8.0rc41") != "0.8.0rc41":
        failed.append(f"version_of linux tag: {version_of('linux-v0.8.0rc41')}")
    appimage = [
        {
            "tag_name": "v0.1.2-rc.2",
            "draft": False,
            "published_at": "2026-06-01",
            "assets": [
                {"name": "4AllPass_0.1.2-rc.2_x64.dmg", "state": "uploaded"},
                {"name": "4AllPass_0.1.2-rc.2_amd64.AppImage", "state": "uploaded"},
            ],
        }
    ]
    picked = {label: tag for label, (tag, _) in choose(appimage).items()}
    if picked != {"macOS Intel": "v0.1.2-rc.2", "Linux Desktop": "v0.1.2-rc.2"}:
        failed.append(f"choose-appimage: {picked}")
    foreign = {
        "tag_name": "docs-2099-01-01",
        "draft": False,
        "published_at": "2099-01-01",
        "assets": [{"name": "Other-macOS.dmg", "state": "uploaded"}],
    }
    if choose([foreign, *dual]) != choose(dual):
        failed.append("foreign release tag replaced the supported download lanes")
    if release_notes(choose(dual), "0.8.0rc83") != [
        "Source version: `0.8.0rc83`.",
        "No eligible published installer: macOS Apple Silicon, Windows, Linux Desktop.",
        "Published version differs from source: macOS Intel, Debian Server.",
    ]:
        failed.append("source and platform release report did not match selected assets")
    # All five fields stay visible; unavailable platforms never get download links.
    preview_buttons, preview_block = render("landjunge/KiraBridge", choose(dual))
    if len(preview_buttons) != len(ORDER) or preview_block.count("<a href=") != 2:
        failed.append("five-field preview did not retain exactly two real download links")
    if preview_block.count("In Vorbereitung / Coming soon") != 3:
        failed.append("missing installers not represented by three placeholders")
    # Exercise the actual write path after the last supported release is deleted.
    # A successful empty API result must clear stale links, but a dry run must not.
    original_api, original_releases = globals()["api"], globals()["all_releases"]
    original_summary = globals()["summary"]
    original_repo, original_cwd = os.environ.get("GITHUB_REPOSITORY"), Path.cwd()
    try:
        globals()["summary"] = lambda _lines: None
        globals()["api"] = lambda _path: {"private": False}
        globals()["all_releases"] = lambda _repo: []
        os.environ["GITHUB_REPOSITORY"] = "landjunge/KiraBridge"
        with tempfile.TemporaryDirectory() as scratch:
            os.chdir(scratch)
            stale = START + '\n<a href="https://example.invalid/deleted">old</a>\n' + END
            for page in ("README.md", "README.de.md"):
                Path(page).write_text(stale)
            BUTTON_DIR.mkdir(parents=True)
            stale_button = BUTTON_DIR / "download-debian-server.svg"
            stale_button.write_text("old")
            unrelated = BUTTON_DIR / "download-custom.svg"
            unrelated.write_text("preserve")

            def api_failure(_path):
                raise SystemExit("Simulated API failure")

            globals()["api"] = api_failure
            try:
                main([])
                failed.append("API failure did not stop the updater")
            except SystemExit:
                pass
            if Path("README.md").read_text() != stale or not stale_button.exists():
                failed.append("API failure modified files")
            globals()["api"] = lambda _path: {"private": False}
            main(["--dry-run"])
            if Path("README.md").read_text() != stale or not stale_button.exists():
                failed.append("empty-release dry run modified files")
            main([])
            if stale_button.read_text() == "old":
                failed.append("deleted release left a stale button instead of a placeholder")
            for page in ("README.md", "README.de.md"):
                if "example.invalid/deleted" in Path(page).read_text():
                    failed.append(f"deleted release left a dead link in {page}")
                if Path(page).read_text().count("In Vorbereitung / Coming soon") != len(ORDER):
                    failed.append(f"{page}: expected five non-clickable placeholders")
            if unrelated.read_text() != "preserve":
                failed.append("unrelated download asset changed")
    finally:
        os.chdir(original_cwd)
        globals()["api"], globals()["all_releases"] = original_api, original_releases
        globals()["summary"] = original_summary
        if original_repo is None:
            os.environ.pop("GITHUB_REPOSITORY", None)
        else:
            os.environ["GITHUB_REPOSITORY"] = original_repo
    if failed:
        raise SystemExit("Self-test failed:\n  " + "\n  ".join(failed))
    print(
        f"Self-test passed ({len(cases)} names, desktop plus linux-remote lanes), "
        f"tool {TOOL_VERSION}"
    )


def main(argv):
    if "--self-test" in argv:
        self_test()
        return
    dry_run = "--dry-run" in argv
    repo = os.environ.get("GITHUB_REPOSITORY")
    if not repo:
        raise SystemExit("GITHUB_REPOSITORY (owner/name) is required")
    private = bool(api(f"/repos/{repo}").get("private"))
    project = Path("pyproject.toml")
    source_version = (
        tomllib.loads(project.read_text(encoding="utf-8")).get("project", {}).get("version")
        if project.is_file()
        else None
    )
    releases = include_current_release(repo, all_releases(repo), source_version)
    chosen = choose(releases, repo=repo)
    rows = [
        f"| {label} | {chosen[label][0]} | `{chosen[label][1]['name']}` |"
        for label in ORDER
        if label in chosen
    ]
    table = ["| Platform | Release | File |", "| --- | --- | --- |", *rows]
    print("\n".join(table))
    problems = verify(repo, private, chosen, releases)
    if problems:
        summary(["### README downloads: not updated", "", *[f"- {p}" for p in problems]])
        raise SystemExit("Not updating README; failed checks:\n  " + "\n  ".join(problems))
    notes = release_notes(chosen, source_version)
    print("\n".join(notes))
    if dry_run:
        print(
            "Dry run: all links verified, no files written."
            if chosen
            else "Dry run: no supported installers; would clear stale buttons, no files written."
        )
        return
    buttons, block = render(repo, chosen)
    write(buttons, block)
    summary(["### README downloads", "", *table, "", *notes])
    print(
        f"Verified {len(chosen)} direct download buttons for {repo} (tool {TOOL_VERSION})"
        if chosen
        else f"Cleared stale download buttons for {repo}; no supported published installers."
    )


if __name__ == "__main__":
    main(sys.argv[1:])
