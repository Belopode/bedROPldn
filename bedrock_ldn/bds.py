"""Linux Bedrock Dedicated Server download, configuration, and lifecycle."""

from __future__ import annotations

import json
import logging
import os
import shutil
import stat
import subprocess
import tempfile
import time
import urllib.request
import zipfile
from pathlib import Path

import trio

logger = logging.getLogger("bedrock_ldn")

DEFAULT_BDS_VERSION = "1.26.62.1"
BDS_LINKS_API = "https://net-secondary.web.minecraft-services.net/api/v1.0/download/links"
BDS_VERSION_URL = "https://www.minecraft.net/bedrockdedicatedserver/bin-linux/bedrock-server-{version}.zip"
HTTP_HEADERS = {"User-Agent": "Mozilla/5.0 (X11; Linux x86_64) BedrockLDN/1.0"}

_BDS_LOG_MARKERS = ("Player connected", "Player disconnected", "ERROR", "WARN")


def resolve_bds_url(version: str = DEFAULT_BDS_VERSION, url: str | None = None) -> str:
    """Resolve the official Linux Bedrock Dedicated Server archive URL."""
    if url:
        return url
    if version and version.lower() != "latest":
        return BDS_VERSION_URL.format(version=version)

    req = urllib.request.Request(BDS_LINKS_API, headers=HTTP_HEADERS)
    with urllib.request.urlopen(req, timeout=20) as resp:
        payload = json.loads(resp.read().decode("utf-8"))

    for entry in payload.get("result", {}).get("links", []):
        if entry.get("downloadType") == "serverBedrockLinux" and entry.get("downloadUrl"):
            return entry["downloadUrl"]

    raise RuntimeError("Could not find serverBedrockLinux link in Minecraft download API")


def _extract_zip_safe(archive: Path, dest: Path) -> None:
    root = dest.resolve()
    with zipfile.ZipFile(archive) as zf:
        for member in zf.infolist():
            target = (dest / member.filename).resolve()
            if not target.is_relative_to(root):
                raise RuntimeError(f"Unsafe archive path: {member.filename}")
            zf.extract(member, dest)


def ensure_bds(
    server_dir: Path,
    *,
    version: str = DEFAULT_BDS_VERSION,
    url: str | None = None,
) -> Path:
    """Download and extract Linux Bedrock Dedicated Server if not present."""
    exe = server_dir / "bedrock_server"
    if exe.is_file():
        return exe

    download_url = resolve_bds_url(version=version, url=url)
    server_dir.mkdir(parents=True, exist_ok=True)
    logger.info("Downloading Bedrock Dedicated Server: %s", download_url)

    fd, tmp_name = tempfile.mkstemp(prefix=".bds-", suffix=".zip", dir=server_dir)
    tmp_path = Path(tmp_name)
    try:
        req = urllib.request.Request(download_url, headers=HTTP_HEADERS)
        with urllib.request.urlopen(req, timeout=60) as resp, os.fdopen(fd, "wb") as out:
            while chunk := resp.read(256 * 1024):
                out.write(chunk)

        logger.info("Extracting Bedrock Dedicated Server to %s ...", server_dir)
        _extract_zip_safe(tmp_path, server_dir)
    finally:
        tmp_path.unlink(missing_ok=True)

    if not exe.is_file():
        raise RuntimeError(f"Extracted archive did not contain {exe}")

    exe.chmod(exe.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    return exe


def _resolve_world_dir(save_abs: Path) -> Path:
    """Locate the actual Bedrock world folder inside save_abs."""
    if (save_abs / "level.dat").is_file():
        return save_abs

    mc_worlds = save_abs / "games" / "com.mojang" / "minecraftWorlds"
    search_roots = [mc_worlds, save_abs] if mc_worlds.is_dir() else [save_abs]
    for root in search_roots:
        for child in sorted(root.iterdir()):
            if child.is_dir() and (child / "level.dat").is_file():
                return child.resolve()

    return save_abs


def _replace_path(dst: Path) -> None:
    if dst.is_symlink() or dst.is_file():
        dst.unlink()
    elif dst.is_dir():
        shutil.rmtree(dst)


def _copy_entry(src: Path, dst: Path) -> None:
    _replace_path(dst)
    if src.is_dir():
        shutil.copytree(src, dst)
    else:
        shutil.copy2(src, dst)


def _sync_world_and_packs(server_dir: Path, world_abs: Path) -> None:
    """Copy the world and any bundled packs from save/ into BDS's server directory."""
    worlds_dir = server_dir / "worlds"
    worlds_dir.mkdir(parents=True, exist_ok=True)
    world_dst = worlds_dir / "save"
    _replace_path(world_dst)
    if any(world_abs.iterdir()):
        shutil.copytree(world_abs, world_dst)
    else:
        world_dst.mkdir(parents=True, exist_ok=True)

    for kind in ("resource_packs", "behavior_packs"):
        src_dir = world_abs / kind
        if not src_dir.is_dir():
            continue
        dst_dir = server_dir / kind
        dst_dir.mkdir(parents=True, exist_ok=True)
        for entry in src_dir.iterdir():
            if entry.name.startswith("."):
                continue
            _copy_entry(entry, dst_dir / entry.name)


def configure_bds(
    server_dir: Path,
    save_dir: Path,
    *,
    world_name: str,
    port: int,
    max_players: int,
) -> None:
    """Copy save_dir's world & packs into BDS and ensure LDN-compatible server.properties."""
    save_abs = save_dir.resolve()
    save_abs.mkdir(parents=True, exist_ok=True)
    world_abs = _resolve_world_dir(save_abs)
    _sync_world_and_packs(server_dir, world_abs)

    props_path = server_dir / "server.properties"
    overrides = {
        "server-name": world_name,
        "level-name": "save",
        "server-port": str(port),
        "max-players": str(max_players),
        "online-mode": "false",
        "allow-list": "false",
        "texturepack-required": "true",
        "transport": "raknet",
        "enable-lan-visibility": "true",
    }

    lines = props_path.read_text(encoding="utf-8").splitlines() if props_path.is_file() else []
    seen: set[str] = set()
    updated: list[str] = []

    for line in lines:
        stripped = line.strip()
        if stripped and not stripped.startswith("#") and "=" in line:
            key = line.split("=", 1)[0].strip()
            if key in overrides:
                updated.append(f"{key}={overrides[key]}")
                seen.add(key)
                continue
        updated.append(line)

    for key, val in overrides.items():
        if key not in seen:
            updated.append(f"{key}={val}")

    props_path.write_text("\n".join(updated) + "\n", encoding="utf-8")


class BedrockServer:
    """Managed Bedrock Dedicated Server child process."""

    def __init__(self, server_dir: Path, *, verbose: bool = False):
        self._dir = server_dir.resolve()
        self._verbose = verbose
        self._proc: subprocess.Popen[str] | None = None
        self.version: str | None = None

    def start(self, timeout: float = 30.0) -> None:
        exe = self._dir / "bedrock_server"
        if not exe.is_file():
            raise FileNotFoundError(f"Bedrock server binary not found: {exe}")

        env = os.environ.copy()
        env["LD_LIBRARY_PATH"] = str(self._dir)
        self._proc = subprocess.Popen(
            [str(exe)],
            cwd=str(self._dir),
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            env=env,
            text=True,
            bufsize=1,
        )

        assert self._proc.stdout is not None
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            line = self._proc.stdout.readline()
            if not line:
                raise RuntimeError(f"Bedrock server exited early (code={self._proc.poll()})")
            text = line.rstrip()
            if "Version:" in text:
                ver = text.split("Version:", 1)[1].strip()
                parts = ver.split(".")
                self.version = ".".join(parts[:3]) if len(parts) >= 3 else ver
            if self._verbose and text:
                logger.debug("[BDS] %s", text)
            if "Server started." in text:
                return

        self.stop()
        raise RuntimeError("Timed out waiting for Bedrock Dedicated Server to start")

    async def pump_logs(self) -> None:
        if not self._proc or not self._proc.stdout:
            return
        stdout = self._proc.stdout
        in_transport_banner = False
        while True:
            line = await trio.to_thread.run_sync(stdout.readline, abandon_on_cancel=True)
            if not line:
                logger.warning("Bedrock server stopped (code=%s)", self._proc.poll())
                return
            text = line.rstrip()
            if not text:
                continue
            if self._verbose:
                logger.debug("[BDS] %s", text)
                continue
            # BDS 1.26.x logs a harmless deprecation banner for transport=raknet (required for LDN)
            if "TRANSPORT TYPE ERROR" in text:
                in_transport_banner = True
                continue
            if in_transport_banner:
                if "==========" in text:
                    in_transport_banner = False
                continue
            if any(marker in text for marker in _BDS_LOG_MARKERS):
                logger.info("[BDS] %s", text)

    def stop(self) -> None:
        if not self._proc or self._proc.poll() is not None:
            return
        try:
            if self._proc.stdin:
                self._proc.stdin.write("stop\n")
                self._proc.stdin.flush()
            self._proc.wait(timeout=6)
        except Exception:
            self._proc.terminate()
            try:
                self._proc.wait(timeout=3)
            except Exception:
                self._proc.kill()
