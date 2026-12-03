"""Encrypted Duskmate Kodi migration transport.

The Worker supplies a single-use object URL. Permanent cloud credentials never
enter Kodi. Archive bytes are encrypted and authenticated before upload.
"""
import base64
import hashlib
import hmac
import json
import http.client
import os
import platform
import shutil
import ssl
import struct
import tempfile
import urllib.parse
import urllib.request
import zipfile

import xbmc
import xbmcgui
import xbmcvfs

from Cryptodome.Cipher import AES

MAGIC = b"DMKB1"
KDF_ROUNDS = 250000
CHUNK = 1024 * 1024
TRANSFER_USER_AGENT = "DuskmateKodiBackup/1"
EXCLUDED_DIRS = {"temp", "cache", "packages", "Thumbnails"}
CANCEL_PROPERTY = "Duskmate.Backup.CancelRequested"
PLAYER_ADDONS = ("plugin.video.themoviedb.helper", "plugin.video.duskmate")
PLAYER_STATE_PREFIXES = (
    "userdata/addon_data/plugin.video.themoviedb.helper/players/",
    "userdata/addon_data/plugin.video.themoviedb.helper/settings.xml",
    "userdata/addon_data/plugin.video.duskmate/reconfigured_players/",
    "userdata/addon_data/plugin.video.duskmate/settings.xml",
    "userdata/playercorefactory.xml",
)
PLAYER_RESTORE_MARKER = "pending-player-restore.json"


def _set_status(value):
    xbmcgui.Window(10000).setProperty("Duskmate.Backup.Status", json.dumps(value, separators=(",", ":")))


def _set_progress(operation, stage, percent, operation_id=None):
    value = {"state": "running", "operation": operation, "stage": stage,
             "progress": max(0, min(100, int(percent)))}
    if operation_id:
        value["operation_id"] = operation_id
    _set_status(value)


def _reset_cancel():
    xbmcgui.Window(10000).clearProperty(CANCEL_PROPERTY)


def request_cancel(operation_id=None):
    xbmcgui.Window(10000).setProperty(CANCEL_PROPERTY, "true")
    value = {"state": "cancelling", "operation": "backup", "stage": "cancelling", "progress": 0}
    if operation_id:
        value["operation_id"] = operation_id
    _set_status(value)


def _check_cancelled():
    if xbmcgui.Window(10000).getProperty(CANCEL_PROPERTY) == "true":
        raise InterruptedError("backup_cancelled")


def _temporary_workspace(prefix):
    """Create transfer work files inside Kodi's writable Android temp directory."""
    root = xbmcvfs.translatePath("special://temp/")
    os.makedirs(root, exist_ok=True)
    # A process kill cannot run the operation's finally block.  Remove only our own orphaned
    # workspaces before starting the next operation so an interrupted backup never consumes the
    # limited internal storage indefinitely.
    for name in os.listdir(root):
        if name.startswith(prefix):
            shutil.rmtree(os.path.join(root, name), ignore_errors=True)
    return tempfile.mkdtemp(prefix=prefix, dir=root)


def _paths(mode):
    home = xbmcvfs.translatePath("special://home/")
    return home, EXCLUDED_DIRS


def _manifest(mode):
    version = xbmc.getInfoLabel("System.BuildVersion") or "unknown"
    major = 0
    try:
        major = int(version.split(".", 1)[0])
    except (ValueError, IndexError):
        pass
    return {
        "format": "duskmate-kodi-backup",
        "schema": 1,
        "mode": mode,
        "kodi_version": version,
        "kodi_major": major,
        "platform": "android" if xbmc.getCondVisibility("System.Platform.Android") else platform.system().lower(),
        "cpu_abi": platform.machine(),
        "contains_secrets": True,
        "excludes": sorted(_paths(mode)[1]),
    }


def _safe_archive(mode, destination):
    root, exclusions = _paths(mode)
    manifest = _manifest(mode)
    player_state = {}
    with zipfile.ZipFile(destination, "w", zipfile.ZIP_DEFLATED, allowZip64=True) as archive:
        for current, dirs, files in os.walk(root):
            _check_cancelled()
            dirs[:] = [name for name in dirs if name not in exclusions]
            for name in files:
                _check_cancelled()
                source = os.path.join(current, name)
                relative = os.path.relpath(source, root).replace("\\", "/")
                if relative.startswith("../") or relative == "kodi.log" or relative.endswith(".log"):
                    continue
                try:
                    archive.write(source, "payload/" + relative)
                    if any(relative == prefix or relative.startswith(prefix) for prefix in PLAYER_STATE_PREFIXES):
                        with open(source, "rb") as player_file:
                            player_state[relative] = hashlib.sha256(player_file.read()).hexdigest()
                except (OSError, IOError):
                    xbmc.log("script.duskmate.backup: skipped unreadable Kodi file", xbmc.LOGWARNING)
        # Player definitions and TMDbHelper's default-player setting are an explicit restore set,
        # not an accidental side-effect of archiving userdata.
        manifest["player_state"] = player_state
        archive.writestr("duskmate-manifest.json", json.dumps(manifest, separators=(",", ":")))
    return manifest


def _set_addon_enabled(addon_id, enabled):
    request = {"jsonrpc": "2.0", "id": 1, "method": "Addons.SetAddonEnabled",
               "params": {"addonid": addon_id, "enabled": bool(enabled)}}
    response = json.loads(xbmc.executeJSONRPC(json.dumps(request)))
    if "error" in response:
        raise RuntimeError("addon_state_change_failed")


def _player_restore_marker():
    folder = xbmcvfs.translatePath("special://profile/addon_data/script.duskmate.backup/")
    os.makedirs(folder, exist_ok=True)
    return os.path.join(folder, PLAYER_RESTORE_MARKER)


def _write_player_restore_marker(manifest):
    with open(_player_restore_marker(), "w", encoding="utf-8") as marker:
        json.dump({"addons": list(PLAYER_ADDONS), "hashes": manifest.get("player_state", {})}, marker,
                  separators=(",", ":"))


def resume_restored_player_addons():
    """Verify restored player state before target add-ons get their first post-restore start."""
    marker = _player_restore_marker()
    if not os.path.exists(marker):
        return False
    with open(marker, "r", encoding="utf-8") as stream:
        pending = json.load(stream)
    root = xbmcvfs.translatePath("special://home/")
    for relative, expected in pending.get("hashes", {}).items():
        target = os.path.join(root, relative.replace("/", os.sep))
        if not os.path.isfile(target):
            raise RuntimeError("restored_player_state_missing")
        with open(target, "rb") as restored:
            if hashlib.sha256(restored.read()).hexdigest() != expected:
                raise RuntimeError("restored_player_state_mismatch")
    for addon_id in pending.get("addons", []):
        _set_addon_enabled(addon_id, True)
    os.remove(marker)
    return True


def _derive(passphrase, salt):
    return hashlib.pbkdf2_hmac("sha256", passphrase, salt, KDF_ROUNDS, dklen=64)


def _ctr_cipher(key, iv):
    initial = int.from_bytes(iv, "big")
    return AES.new(key, AES.MODE_CTR, nonce=b"", initial_value=initial)


def _encrypt(source, destination, passphrase, progress=None):
    salt, iv = os.urandom(16), os.urandom(16)
    material = _derive(passphrase, salt)
    cipher = _ctr_cipher(material[:32], iv)
    header = MAGIC + struct.pack(">I", KDF_ROUNDS) + salt + iv
    digest = hmac.new(material[32:], header, hashlib.sha256)
    total = max(1, os.path.getsize(source))
    consumed = 0
    with open(source, "rb") as src, open(destination, "wb") as out:
        out.write(header)
        while True:
            _check_cancelled()
            chunk = src.read(CHUNK)
            if not chunk:
                break
            encrypted = cipher.encrypt(chunk)
            digest.update(encrypted)
            out.write(encrypted)
            consumed += len(chunk)
            if progress:
                progress(consumed, total)
        out.write(digest.digest())


def _decrypt(source, destination, passphrase):
    size = os.path.getsize(source)
    header_size = len(MAGIC) + 4 + 16 + 16
    if size <= header_size + 32:
        raise ValueError("backup_invalid")
    with open(source, "rb") as src:
        header = src.read(header_size)
        if not header.startswith(MAGIC):
            raise ValueError("backup_invalid")
        rounds = struct.unpack(">I", header[len(MAGIC):len(MAGIC) + 4])[0]
        if rounds < 100000 or rounds > 1000000:
            raise ValueError("backup_invalid")
        salt = header[len(MAGIC) + 4:len(MAGIC) + 20]
        iv = header[len(MAGIC) + 20:header_size]
        material = hashlib.pbkdf2_hmac("sha256", passphrase, salt, rounds, dklen=64)
        digest = hmac.new(material[32:], header, hashlib.sha256)
        remaining = size - header_size - 32
        cipher = _ctr_cipher(material[:32], iv)
        with open(destination, "wb") as out:
            while remaining:
                chunk = src.read(min(CHUNK, remaining))
                if not chunk:
                    raise ValueError("backup_invalid")
                remaining -= len(chunk)
                digest.update(chunk)
                out.write(cipher.decrypt(chunk))
            supplied = src.read(32)
        if not hmac.compare_digest(digest.digest(), supplied):
            os.remove(destination)
            raise ValueError("backup_password_or_integrity")


def _upload(url, path, operation_id=None):
    size = os.path.getsize(path)
    sha = hashlib.sha256()
    with open(path, "rb") as stream:
        while True:
            _check_cancelled()
            chunk = stream.read(CHUNK)
            if not chunk:
                break
            sha.update(chunk)
    parsed = urllib.parse.urlsplit(url)
    if parsed.scheme != "https" or not parsed.hostname:
        raise ValueError("backup_upload_url_invalid")
    connection = http.client.HTTPSConnection(
        parsed.hostname,
        parsed.port,
        timeout=120,
        context=ssl.create_default_context(),
    )
    target = urllib.parse.urlunsplit(("", "", parsed.path, parsed.query, ""))
    try:
        connection.putrequest("PUT", target)
        connection.putheader("Content-Type", "application/vnd.duskmate.kodi-backup")
        connection.putheader("Content-Length", str(size))
        connection.putheader("X-Duskmate-Sha256", sha.hexdigest())
        connection.endheaders()
        with open(path, "rb") as body:
            sent = 0
            while True:
                _check_cancelled()
                chunk = body.read(CHUNK)
                if not chunk:
                    break
                connection.send(chunk)
                sent += len(chunk)
                _set_progress("backup", "uploading", 70 + int(25 * sent / max(1, size)), operation_id)
        response = connection.getresponse()
        response.read()
        if response.status not in (200, 201):
            raise IOError("backup_upload_failed")
    finally:
        connection.close()
    return size, sha.hexdigest()


def _download(url, destination):
    parsed = urllib.parse.urlsplit(url)
    if parsed.scheme != "https" or not parsed.hostname:
        raise ValueError("backup_download_url_invalid")
    request = urllib.request.Request(url, headers={"User-Agent": TRANSFER_USER_AGENT}, method="GET")
    with urllib.request.urlopen(request, timeout=120) as response, open(destination, "wb") as out:
        shutil.copyfileobj(response, out, CHUNK)


def _complete(url):
    if not url:
        return False
    parsed = urllib.parse.urlsplit(url)
    if parsed.scheme != "https" or not parsed.hostname:
        raise ValueError("backup_completion_url_invalid")
    request = urllib.request.Request(
        url, data=b"", headers={"User-Agent": TRANSFER_USER_AGENT}, method="POST"
    )
    with urllib.request.urlopen(request, timeout=30) as response:
        response.read()
        if response.status not in (200, 204):
            raise IOError("backup_cleanup_failed")
    return True


def _extract_checked(archive_path, expected_major=None):
    root = xbmcvfs.translatePath("special://home/")
    with zipfile.ZipFile(archive_path, "r") as archive:
        manifest = json.loads(archive.read("duskmate-manifest.json").decode("utf-8"))
        current = _manifest(manifest.get("mode", "move"))
        if manifest.get("platform") != current.get("platform"):
            raise ValueError("incompatible_platform")
        if manifest.get("mode") == "full" and int(manifest.get("kodi_major") or 0) != int(current.get("kodi_major") or 0):
            raise ValueError("incompatible_kodi_major")
        for item in archive.infolist():
            if not item.filename.startswith("payload/") or item.is_dir():
                continue
            relative = item.filename[len("payload/"):]
            target = os.path.abspath(os.path.join(root, relative))
            if not target.startswith(os.path.abspath(root) + os.sep):
                raise ValueError("unsafe_archive_path")
            os.makedirs(os.path.dirname(target), exist_ok=True)
            with archive.open(item) as src, open(target, "wb") as out:
                shutil.copyfileobj(src, out, CHUNK)
    return manifest


def _restore_archive_with_stopped_players(archive_path):
    disabled = []
    try:
        for addon_id in PLAYER_ADDONS:
            _set_addon_enabled(addon_id, False)
            disabled.append(addon_id)
        manifest = _extract_checked(archive_path)
        _write_player_restore_marker(manifest)
        return manifest
    except Exception:
        for addon_id in disabled:
            try:
                _set_addon_enabled(addon_id, True)
            except Exception:
                pass
        raise


def backup_cloud(upload_url, passphrase_b64, mode="move", operation_id=None):
    mode = mode if mode in ("move", "full") else "move"
    passphrase = base64.urlsafe_b64decode(passphrase_b64 + "===")
    work = _temporary_workspace("duskmate-backup-")
    try:
        _reset_cancel()
        archive = os.path.join(work, "kodi.zip")
        encrypted = os.path.join(work, "kodi.dmkb")
        _set_progress("backup", "collecting", 10, operation_id)
        manifest = _safe_archive(mode, archive)
        _set_progress("backup", "encrypting", 45, operation_id)
        _encrypt(
            archive,
            encrypted,
            passphrase,
            lambda done, total: _set_progress(
                "backup", "encrypting", 45 + int(24 * done / max(1, total)), operation_id,
            ),
        )
        _set_progress("backup", "uploading", 70, operation_id)
        size, digest = _upload(upload_url, encrypted, operation_id)
        _set_status({"state": "complete", "operation": "backup", "stage": "complete", "progress": 100,
                     "operation_id": operation_id, "size_bytes": size, "sha256": digest, "manifest": manifest})
    except InterruptedError:
        xbmc.log("script.duskmate.backup: cloud backup cancelled", xbmc.LOGDEBUG)
        _set_status({"state": "cancelled", "operation": "backup", "stage": "cancelled", "progress": 0,
                     "operation_id": operation_id})
    except Exception as error:
        xbmc.log("script.duskmate.backup: cloud backup failed: %s" % type(error).__name__, xbmc.LOGERROR)
        _set_status({"state": "failed", "operation": "backup", "operation_id": operation_id,
                     "code": str(error) if str(error) in ("backup_upload_failed",) else "backup_failed"})
        raise
    finally:
        _reset_cancel()
        shutil.rmtree(work, ignore_errors=True)


def restore_cloud(download_url, passphrase_b64, completion_url=None, operation_id=None):
    passphrase = base64.urlsafe_b64decode(passphrase_b64 + "===")
    work = _temporary_workspace("duskmate-restore-")
    stage = "download"
    try:
        encrypted = os.path.join(work, "kodi.dmkb")
        archive = os.path.join(work, "kodi.zip")
        _download(download_url, encrypted)
        stage = "decrypt"
        _decrypt(encrypted, archive, passphrase)
        stage = "extract"
        manifest = _restore_archive_with_stopped_players(archive)
        stage = "complete"
        cleanup_pending = False
        try:
            _complete(completion_url)
        except Exception:
            cleanup_pending = True
            xbmc.log("script.duskmate.backup: restore complete; cloud cleanup deferred", xbmc.LOGWARNING)
        _set_status({"state": "complete", "operation": "restore", "operation_id": operation_id, "restart_required": True,
                     "cleanup_pending": cleanup_pending, "manifest": manifest})
    except Exception as error:
        http_status = getattr(error, "code", None)
        code = str(error) if str(error) in {
            "backup_password_or_integrity",
            "incompatible_platform",
            "incompatible_kodi_major",
            "unsafe_archive_path",
        } else (
            "restore_%s_http_%s" % (stage, int(http_status))
            if isinstance(http_status, int)
            else "restore_%s_failed" % stage
        )
        xbmc.log("script.duskmate.backup: cloud restore failed: %s" % type(error).__name__, xbmc.LOGERROR)
        _set_status({"state": "failed", "operation": "restore", "operation_id": operation_id, "stage": stage, "code": code})
        raise
    finally:
        shutil.rmtree(work, ignore_errors=True)
