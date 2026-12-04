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
import xml.etree.ElementTree as ET

import xbmc
import xbmcgui
import xbmcvfs

from Cryptodome.Cipher import AES
from .credentials import SENSITIVE_FILES, _scrub_json, _sensitive

MAGIC = b"DMKB1"
KDF_ROUNDS = 250000
CHUNK = 1024 * 1024
TRANSFER_USER_AGENT = "DuskmateKodiBackup/1"
EXCLUDED_DIRS = {"temp", "cache", "packages", "Thumbnails"}
CANCEL_PROPERTY = "Duskmate.Backup.CancelRequested"
CONFIG_RESTORE_MARKER = "pending-addon-restore.json"
HARDWARE_SETTING_PREFIXES = ("audiooutput.", "videoscreen.", "display.")
HARDWARE_SETTING_IDS = {"videoplayer.adjustrefreshrate", "videoplayer.usedisplayasclock"}
OFFICIAL_REPOSITORIES = {"repository.xbmc.org"}


def _localized(string_id, fallback):
    """Resolve this add-on's own strings without importing xbmcaddon in test hosts."""
    try:
        import xbmcaddon
        value = xbmcaddon.Addon().getLocalizedString(string_id)
        return value or fallback
    except (ImportError, AttributeError, RuntimeError, TypeError):
        return fallback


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


def _portable_file(relative, source, include_logins):
    """Return portable bytes, or None when an opaque credential store must fail closed."""
    if include_logins or not relative.startswith("userdata/addon_data/"):
        return None, False
    name = os.path.basename(relative).lower()
    if name in SENSITIVE_FILES or name.endswith((".db", ".sqlite", ".sqlite3")):
        return b"", True
    if name == "settings.xml":
        try:
            with open(source, "rb") as raw:
                original = raw.read()
            tree = ET.parse(source)
            changed = 0
            for node in tree.getroot().iter("setting"):
                if _sensitive(node.get("id")):
                    node.set("value", "")
                    node.text = ""
                    changed += 1
            if not changed:
                return original, False
            import io
            stream = io.BytesIO()
            tree.write(stream, encoding="utf-8", xml_declaration=True)
            return stream.getvalue(), False
        except (OSError, ET.ParseError):
            return b"", True
    if name.endswith(".json"):
        try:
            with open(source, "rb") as raw:
                original = raw.read()
            value = json.loads(original.decode("utf-8"))
            if not _scrub_json(value):
                return original, False
            return json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode("utf-8"), False
        except (OSError, ValueError, TypeError):
            return b"", True
    return None, False


def _jsonrpc(method, params=None):
    request = {"jsonrpc": "2.0", "id": 1, "method": method}
    if params is not None:
        request["params"] = params
    response = json.loads(xbmc.executeJSONRPC(json.dumps(request, separators=(",", ":"))))
    if "error" in response:
        raise RuntimeError("kodi_jsonrpc_failed")
    return response.get("result") or {}


def _addon_inventory():
    """Record installed add-ons without ever archiving their executable packages."""
    result = _jsonrpc("Addons.GetAddons", {
        "enabled": "all",
        "properties": ["version", "enabled", "installed", "origin", "path"],
    })
    inventory = []
    if not isinstance(result, dict):
        return inventory
    for addon in result.get("addons", []):
        addon_id = str(addon.get("addonid") or "").strip()
        if not addon_id or addon_id == "script.duskmate.backup":
            continue
        origin = str(addon.get("origin") or "").strip()
        inventory.append({
            "id": addon_id,
            "version": str(addon.get("version") or ""),
            "enabled": bool(addon.get("enabled", True)),
            "origin": origin,
            "source": "official" if origin in OFFICIAL_REPOSITORIES else ("repository" if origin else "zip"),
        })
    return sorted(inventory, key=lambda value: value["id"])


def _repository_sources(root):
    """Record user-entered source addresses for a user-facing re-add checklist only."""
    path = os.path.join(root, "userdata", "sources.xml")
    if not xbmcgui.Dialog().yesno(
        _localized(30165, "Duskmate Backup"),
        message=_localized(
            30166,
            "Allow Duskmate Backup to read Kodi's file-source list for the restore checklist?",
        ),
    ) or not os.path.isfile(path):
        return []
    try:
        tree = ET.parse(path)
    except (OSError, ET.ParseError):
        return []
    sources = []
    for source in tree.getroot().iter("source"):
        name = (source.findtext("name") or "").strip()
        for node in source.findall("path"):
            address = (node.text or "").strip()
            if address:
                sources.append({"name": name, "address": address})
    return sources


def _installed_addons():
    try:
        result = _jsonrpc("Addons.GetAddons", {"enabled": "all", "properties": ["version"]})
    except RuntimeError:
        return {}
    if not isinstance(result, dict):
        return {}
    return {str(item.get("addonid")): str(item.get("version") or "")
            for item in result.get("addons", []) if item.get("addonid")}


def _request_official_installs(manifest):
    requested = []
    if not hasattr(xbmc, "executebuiltin"):
        return requested
    installed = _installed_addons()
    candidates = []
    for addon in manifest.get("addons", []):
        addon_id = addon.get("id")
        if addon.get("source") != "official" or not addon_id or addon_id in installed:
            continue
        candidates.append(addon_id)
    if not candidates or not xbmcgui.Dialog().yesno(
        _localized(30165, "Duskmate Backup"),
        message=_localized(
            30167,
            "Install the missing add-ons from Kodi's official repository now?",
        ),
    ):
        return requested
    for addon_id in candidates:
        xbmc.executebuiltin("InstallAddon(%s)" % addon_id)
        requested.append(addon_id)
    return requested


def _pending_addon_root():
    folder = xbmcvfs.translatePath("special://profile/addon_data/script.duskmate.backup/")
    return os.path.join(folder, "pending-addon-data")


def _copy_stream(source, target):
    os.makedirs(os.path.dirname(target), exist_ok=True)
    with source as src, open(target, "wb") as out:
        shutil.copyfileobj(src, out, CHUNK)


def resume_pending_addon_settings():
    """Apply staged settings only after the user/source has installed the add-on."""
    root = _pending_addon_root()
    if not os.path.isdir(root):
        return {"applied": [], "pending": []}
    installed = _installed_addons()
    destination = os.path.join(xbmcvfs.translatePath("special://home/"), "userdata", "addon_data")
    applied, pending = [], []
    for addon_id in sorted(os.listdir(root)):
        source = os.path.join(root, addon_id)
        if not os.path.isdir(source):
            continue
        if addon_id not in installed:
            pending.append(addon_id)
            continue
        target = os.path.join(destination, addon_id)
        if os.path.isdir(target):
            shutil.rmtree(target)
        shutil.copytree(source, target)
        shutil.rmtree(source)
        applied.append(addon_id)
    if os.path.isdir(root) and not os.listdir(root):
        os.rmdir(root)
    result = {"applied": applied, "pending": pending}
    _set_status({"state": "complete", "operation": "apply_addon_settings", "result": result})
    return result


def _safe_archive(mode, destination, app_configuration_b64=None, include_addons=True, include_logins=False):
    root, exclusions = _paths(mode)
    manifest = _manifest(mode)
    configuration_state = {}
    credential_files_excluded = []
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
                # Add-on packages are code and are never redistributed in a backup.  The
                # manifest records how Kodi can reinstall them from their original source.
                if relative.startswith("addons/"):
                    continue
                if not include_addons and relative.startswith("userdata/addon_data/"):
                    continue
                try:
                    portable, excluded = _portable_file(relative, source, include_logins)
                    if excluded:
                        credential_files_excluded.append(relative)
                        continue
                    if portable is None:
                        archive.write(source, "payload/" + relative)
                    else:
                        archive.writestr("payload/" + relative, portable)
                    if relative.startswith("userdata/addon_data/"):
                        if portable is not None:
                            configuration_state[relative] = hashlib.sha256(portable).hexdigest()
                        else:
                            with open(source, "rb") as configuration_file:
                                configuration_state[relative] = hashlib.sha256(configuration_file.read()).hexdigest()
                except (OSError, IOError):
                    xbmc.log("script.duskmate.backup: skipped unreadable Kodi file", xbmc.LOGWARNING)
        # Add-on data is copied generically and faithfully. Duskmate does not identify,
        # curate or special-case player definitions inside the user's own configuration.
        manifest["configuration_state"] = configuration_state
        manifest["groups"] = {"kodi_settings": True, "addons": bool(include_addons), "logins": bool(include_logins)}
        manifest["addon_packages"] = "excluded"
        manifest["addons"] = _addon_inventory() if include_addons else []
        manifest["repository_sources"] = _repository_sources(root) if include_addons else []
        manifest["credential_files_excluded"] = credential_files_excluded
        if app_configuration_b64:
            app_configuration = base64.urlsafe_b64decode(app_configuration_b64 + "===")
            if len(app_configuration) > 256 * 1024:
                raise ValueError("app_configuration_too_large")
            archive.writestr("duskmate-app-configuration.json", app_configuration)
            manifest["app_configuration"] = "included"
        archive.writestr("duskmate-manifest.json", json.dumps(manifest, separators=(",", ":")))
    return manifest


def _set_addon_enabled(addon_id, enabled):
    request = {"jsonrpc": "2.0", "id": 1, "method": "Addons.SetAddonEnabled",
               "params": {"addonid": addon_id, "enabled": bool(enabled)}}
    response = json.loads(xbmc.executeJSONRPC(json.dumps(request)))
    if "error" in response:
        raise RuntimeError("addon_state_change_failed")


def _configuration_restore_marker():
    folder = xbmcvfs.translatePath("special://profile/addon_data/script.duskmate.backup/")
    os.makedirs(folder, exist_ok=True)
    return os.path.join(folder, CONFIG_RESTORE_MARKER)


def _write_configuration_restore_marker(manifest, addons):
    with open(_configuration_restore_marker(), "w", encoding="utf-8") as marker:
        json.dump({"addons": list(addons), "hashes": manifest.get("configuration_state", {})}, marker,
                  separators=(",", ":"))


def resume_restored_addons():
    """Verify restored add-on configuration before its first post-restore start."""
    marker = _configuration_restore_marker()
    if not os.path.exists(marker):
        return False
    with open(marker, "r", encoding="utf-8") as stream:
        pending = json.load(stream)
    root = xbmcvfs.translatePath("special://home/")
    for relative, expected in pending.get("hashes", {}).items():
        target = os.path.join(root, relative.replace("/", os.sep))
        if not os.path.isfile(target):
            raise RuntimeError("restored_addon_state_missing")
        with open(target, "rb") as restored:
            if hashlib.sha256(restored.read()).hexdigest() != expected:
                raise RuntimeError("restored_addon_state_mismatch")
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
        requested = _request_official_installs(manifest)
        installed = _installed_addons()
        pending = set()
        for item in archive.infolist():
            if not item.filename.startswith("payload/") or item.is_dir():
                continue
            relative = item.filename[len("payload/"):]
            parts = relative.split("/")
            addon_id = parts[2] if len(parts) > 3 and parts[:2] == ["userdata", "addon_data"] else None
            if addon_id and addon_id not in installed:
                pending.add(addon_id)
                relative_inside_addon = os.path.join(*parts[3:])
                target = os.path.abspath(os.path.join(_pending_addon_root(), addon_id, relative_inside_addon))
                allowed_root = os.path.abspath(_pending_addon_root())
            else:
                target = os.path.abspath(os.path.join(root, relative))
                allowed_root = os.path.abspath(root)
            if not target.startswith(allowed_root + os.sep):
                raise ValueError("unsafe_archive_path")
            _copy_stream(archive.open(item), target)
        installed_after = _installed_addons()
        inventory = {item.get("id"): item for item in manifest.get("addons", [])}
        manifest["restore_summary"] = {
            "official_install_requested": requested,
            "settings_applied": sorted(addon_id for addon_id in installed_after if addon_id in inventory),
            "re_add_sources": sorted(item.get("id") for item in manifest.get("addons", [])
                                     if item.get("source") == "repository" and item.get("id") in pending),
            "manual_zip_install": sorted(item.get("id") for item in manifest.get("addons", [])
                                         if item.get("source") == "zip" and item.get("id") in pending),
            "pending_settings": sorted(pending),
            "different_version": sorted(item["id"] for item in manifest.get("addons", [])
                                        if item.get("id") in installed_after and item.get("version")
                                        and installed_after[item["id"]] != item.get("version")),
        }
    return manifest


def _hardware_settings(path):
    if not os.path.isfile(path):
        return {}
    try:
        root = ET.parse(path).getroot()
        return {node.get("id"): (node.get("value"), node.text) for node in root.iter("setting")
                if node.get("id") and (node.get("id").startswith(HARDWARE_SETTING_PREFIXES) or node.get("id") in HARDWARE_SETTING_IDS)}
    except (OSError, ET.ParseError):
        return {}


def _restore_hardware_settings(path, values):
    if not values or not os.path.isfile(path):
        return 0
    tree = ET.parse(path)
    changed = 0
    for node in tree.getroot().iter("setting"):
        if node.get("id") not in values:
            continue
        value, text = values[node.get("id")]
        if value is None:
            node.attrib.pop("value", None)
        else:
            node.set("value", value)
        node.text = text
        changed += 1
    tree.write(path, encoding="utf-8", xml_declaration=True)
    return changed


def _restore_archive_with_stopped_addons(archive_path, keep_hardware=True):
    disabled = []
    root = xbmcvfs.translatePath("special://home/")
    guisettings = os.path.join(root, "userdata", "guisettings.xml")
    if keep_hardware:
        keep_hardware = xbmcgui.Dialog().yesno(
            _localized(30165, "Duskmate Backup"),
            message=_localized(
                30168,
                "Read this TV's current Kodi display and audio settings so they can be kept?",
            ),
        )
    if keep_hardware and not os.path.isfile(guisettings):
        keep_hardware = False
    hardware = _hardware_settings(guisettings) if keep_hardware else {}
    try:
        with zipfile.ZipFile(archive_path, "r") as archive:
            archived_manifest = json.loads(archive.read("duskmate-manifest.json").decode("utf-8"))
        installed = _installed_addons()
        affected = sorted(item.get("id") for item in archived_manifest.get("addons", [])
                          if item.get("id") in installed)
        for addon_id in affected:
            _set_addon_enabled(addon_id, False)
            disabled.append(addon_id)
        manifest = _extract_checked(archive_path)
        if keep_hardware:
            manifest["hardware_settings_kept"] = _restore_hardware_settings(guisettings, hardware)
        _write_configuration_restore_marker(manifest, disabled)
        return manifest
    except Exception:
        for addon_id in disabled:
            try:
                _set_addon_enabled(addon_id, True)
            except Exception:
                pass
        raise


def _app_configuration(archive_path):
    with zipfile.ZipFile(archive_path, "r") as archive:
        try:
            value = archive.read("duskmate-app-configuration.json")
        except KeyError:
            return None
    if len(value) > 256 * 1024:
        raise ValueError("app_configuration_too_large")
    return base64.urlsafe_b64encode(value).decode("ascii").rstrip("=")


def backup_cloud(upload_url, passphrase_b64, mode="move", operation_id=None, app_configuration_b64=None,
                 include_addons=True, include_logins=False):
    mode = mode if mode in ("move", "full") else "move"
    passphrase = base64.urlsafe_b64decode(passphrase_b64 + "===")
    work = _temporary_workspace("duskmate-backup-")
    try:
        _reset_cancel()
        archive = os.path.join(work, "kodi.zip")
        encrypted = os.path.join(work, "kodi.dmkb")
        _set_progress("backup", "collecting", 10, operation_id)
        manifest = _safe_archive(mode, archive, app_configuration_b64, include_addons, include_logins)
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


def restore_cloud(download_url, passphrase_b64, completion_url=None, operation_id=None, keep_hardware=True):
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
        app_configuration = _app_configuration(archive)
        manifest = _restore_archive_with_stopped_addons(archive, keep_hardware)
        stage = "complete"
        cleanup_pending = False
        try:
            _complete(completion_url)
        except Exception:
            cleanup_pending = True
            xbmc.log("script.duskmate.backup: restore complete; cloud cleanup deferred", xbmc.LOGWARNING)
        status = {"state": "complete", "operation": "restore", "operation_id": operation_id, "restart_required": True,
                  "cleanup_pending": cleanup_pending, "manifest": manifest}
        if app_configuration:
            status["app_configuration"] = app_configuration
        _set_status(status)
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
