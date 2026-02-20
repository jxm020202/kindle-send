#!/usr/bin/env python3
"""kindle-send: Convert any file and send it to your Kindle."""

import argparse
import json
import mimetypes
import os
import shutil
import subprocess
import sys
import tempfile
import webbrowser
from pathlib import Path

import stkclient

# Where we store OAuth credentials
CONFIG_DIR = Path.home() / ".config" / "kindle-send"
CLIENT_FILE = CONFIG_DIR / "client.json"

# Formats that Send to Kindle accepts natively (no conversion needed)
KINDLE_NATIVE = {
    ".pdf", ".epub", ".doc", ".docx", ".txt", ".rtf",
    ".htm", ".html", ".png", ".gif", ".jpg", ".jpeg", ".bmp",
}

# Formats that calibre's ebook-convert can handle -> epub
CALIBRE_INPUTS = {
    ".cbz", ".cbr", ".cbc", ".chm", ".djvu", ".docx", ".epub",
    ".fb2", ".html", ".htm", ".lit", ".lrf", ".mobi", ".odt",
    ".pdb", ".pml", ".rb", ".rtf", ".snb", ".tcr", ".txt", ".azw",
    ".azw3", ".azw4", ".kfx", ".prc",
}

# Formats that pandoc handles well -> epub
PANDOC_INPUTS = {
    ".md", ".markdown", ".rst", ".tex", ".latex", ".org",
    ".adoc", ".asciidoc", ".ipynb", ".docx", ".odt", ".rtf",
    ".html", ".htm", ".txt", ".csv", ".tsv", ".json", ".xml",
}

EBOOK_CONVERT = shutil.which("ebook-convert") or "/Applications/calibre.app/Contents/MacOS/ebook-convert"
PANDOC = shutil.which("pandoc") or "pandoc"


def get_client() -> stkclient.Client:
    """Load saved client or run OAuth login flow."""
    if CLIENT_FILE.exists():
        with open(CLIENT_FILE) as f:
            return stkclient.Client.load(f)
    return login()


def login() -> stkclient.Client:
    """Run OAuth2 login flow and save credentials."""
    CONFIG_DIR.mkdir(parents=True, exist_ok=True)

    auth = stkclient.OAuth2()
    signin_url = auth.get_signin_url()

    print("\n--- Kindle Account Login ---")
    print("Opening your browser to sign in to Amazon...")
    print(f"\nIf it doesn't open, go to:\n{signin_url}\n")
    webbrowser.open(signin_url)

    redirect_url = input("After signing in, paste the URL you were redirected to:\n> ").strip()

    client = auth.create_client(redirect_url)

    with open(CLIENT_FILE, "w") as f:
        client.dump(f)
    print("Credentials saved. You won't need to login again.\n")
    return client


def list_devices(client: stkclient.Client) -> list:
    """List all Kindle devices on the account."""
    resp = client.get_owned_devices()
    devices = resp.owned_devices
    if not devices:
        print("No Kindle devices found on this account.")
        sys.exit(1)
    return devices


def pick_device(client: stkclient.Client) -> list[str]:
    """Let user pick a device or send to all."""
    devices = list_devices(client)

    print("\nYour Kindle devices:")
    for i, d in enumerate(devices):
        name = getattr(d, "device_name", None) or getattr(d, "alias", None) or "Unknown"
        serial = d.device_serial_number
        print(f"  [{i + 1}] {name} ({serial})")
    print(f"  [0] Send to ALL devices")

    choice = input("\nPick a device number: ").strip()

    if choice == "0":
        return [d.device_serial_number for d in devices]

    try:
        idx = int(choice) - 1
        if 0 <= idx < len(devices):
            return [devices[idx].device_serial_number]
    except ValueError:
        pass

    print("Invalid choice, sending to all devices.")
    return [d.device_serial_number for d in devices]


def needs_conversion(filepath: Path) -> bool:
    """Check if file needs to be converted before sending."""
    return filepath.suffix.lower() not in KINDLE_NATIVE


def convert_with_calibre(src: Path, dst: Path) -> bool:
    """Convert using calibre's ebook-convert."""
    if not os.path.isfile(EBOOK_CONVERT):
        return False
    try:
        result = subprocess.run(
            [EBOOK_CONVERT, str(src), str(dst)],
            capture_output=True, text=True, timeout=120,
        )
        return result.returncode == 0 and dst.exists()
    except (subprocess.TimeoutExpired, FileNotFoundError):
        return False


def convert_with_pandoc(src: Path, dst: Path) -> bool:
    """Convert using pandoc."""
    try:
        result = subprocess.run(
            [PANDOC, str(src), "-o", str(dst), "--standalone"],
            capture_output=True, text=True, timeout=120,
        )
        return result.returncode == 0 and dst.exists()
    except (subprocess.TimeoutExpired, FileNotFoundError):
        return False


def convert_file(filepath: Path) -> Path:
    """Convert file to a Kindle-compatible format. Returns path to converted file."""
    suffix = filepath.suffix.lower()

    # Already compatible — no conversion
    if not needs_conversion(filepath):
        return filepath

    # Pick target format: EPUB for most things, keeps best formatting
    tmp_dir = Path(tempfile.mkdtemp(prefix="kindle-send-"))
    target = tmp_dir / (filepath.stem + ".epub")

    print(f"Converting {filepath.name} -> EPUB...")

    # Try calibre first (handles the most formats)
    if suffix in CALIBRE_INPUTS:
        if convert_with_calibre(filepath, target):
            print("Converted with calibre.")
            return target
        print("Calibre conversion failed, trying pandoc...")

    # Try pandoc
    if suffix in PANDOC_INPUTS:
        if convert_with_pandoc(filepath, target):
            print("Converted with pandoc.")
            return target
        print("Pandoc conversion failed...")

    # Last resort: try both anyway (they might handle unknown extensions)
    if convert_with_calibre(filepath, target):
        print("Converted with calibre.")
        return target
    if convert_with_pandoc(filepath, target):
        print("Converted with pandoc.")
        return target

    print(f"Could not convert {filepath.name}. Attempting to send as-is.")
    return filepath


def extract_metadata(filepath: Path) -> tuple[str, str]:
    """Try to extract title and author from the file."""
    title = filepath.stem.replace("_", " ").replace("-", " ").title()
    author = "Unknown"

    # Try ebook-meta from calibre for ebook files
    if filepath.suffix.lower() in CALIBRE_INPUTS | {".epub", ".pdf"}:
        try:
            result = subprocess.run(
                ["ebook-meta", str(filepath)],
                capture_output=True, text=True, timeout=10,
            )
            for line in result.stdout.splitlines():
                if line.startswith("Title"):
                    t = line.split(":", 1)[1].strip()
                    if t and t.lower() != "unknown":
                        title = t
                elif line.startswith("Author"):
                    a = line.split(":", 1)[1].strip()
                    if a and a.lower() != "unknown":
                        author = a
        except (FileNotFoundError, subprocess.TimeoutExpired):
            pass

    return title, author


def send_file(filepath: Path, client: stkclient.Client, targets: list[str],
              title: str | None = None, author: str | None = None):
    """Convert if needed and send to Kindle."""
    if not filepath.exists():
        print(f"File not found: {filepath}")
        sys.exit(1)

    size_mb = filepath.stat().st_size / (1024 * 1024)
    print(f"\nFile: {filepath.name} ({size_mb:.1f} MB)")

    if size_mb > 200:
        print("File exceeds 200MB limit. Cannot send to Kindle.")
        sys.exit(1)

    # Convert if needed
    send_path = convert_file(filepath)

    # Extract metadata
    auto_title, auto_author = extract_metadata(filepath)
    title = title or auto_title
    author = author or auto_author

    # Determine format string for stkclient
    fmt = send_path.suffix.lstrip(".").upper()

    print(f"Sending \"{title}\" by {author} ({fmt})...")

    try:
        client.send_file(str(send_path), targets, author=author, title=title)
        print("Sent to Kindle!")
    except Exception as e:
        print(f"Send failed: {e}")
        sys.exit(1)
    finally:
        # Clean up temp files
        if send_path != filepath and send_path.parent.name.startswith("kindle-send-"):
            shutil.rmtree(send_path.parent, ignore_errors=True)


def main():
    parser = argparse.ArgumentParser(
        prog="kindle-send",
        description="Convert any file and send it to your Kindle.",
    )
    sub = parser.add_subparsers(dest="command")

    # send (default)
    send_p = sub.add_parser("send", help="Send a file to Kindle")
    send_p.add_argument("file", type=Path, help="File to send")
    send_p.add_argument("--title", help="Override title")
    send_p.add_argument("--author", help="Override author")
    send_p.add_argument("--device", help="Device serial number (default: pick interactively)")

    # login
    sub.add_parser("login", help="Login to your Amazon account")

    # logout
    sub.add_parser("logout", help="Remove saved credentials")

    # devices
    sub.add_parser("devices", help="List your Kindle devices")

    args = parser.parse_args()

    # No subcommand but a file argument — treat as send
    if args.command is None:
        # Check if there's a positional arg that looks like a file
        if len(sys.argv) > 1 and not sys.argv[1].startswith("-"):
            args.command = "send"
            args.file = Path(sys.argv[1])
            args.title = None
            args.author = None
            args.device = None
        else:
            parser.print_help()
            sys.exit(0)

    if args.command == "login":
        client = login()
        devices = list_devices(client)
        print("\nLogin successful! Your devices:")
        for d in devices:
            name = getattr(d, "device_name", None) or getattr(d, "alias", None) or "Unknown"
            print(f"  - {name} ({d.device_serial_number})")

    elif args.command == "logout":
        if CLIENT_FILE.exists():
            CLIENT_FILE.unlink()
            print("Credentials removed.")
        else:
            print("No credentials found.")

    elif args.command == "devices":
        client = get_client()
        devices = list_devices(client)
        print("\nYour Kindle devices:")
        for d in devices:
            name = getattr(d, "device_name", None) or getattr(d, "alias", None) or "Unknown"
            print(f"  - {name} ({d.device_serial_number})")

    elif args.command == "send":
        client = get_client()
        if args.device:
            targets = [args.device]
        else:
            targets = pick_device(client)
        send_file(args.file, client, targets, title=args.title, author=args.author)


if __name__ == "__main__":
    main()
