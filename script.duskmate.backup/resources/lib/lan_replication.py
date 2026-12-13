"""Direct, resumable, end-to-end encrypted household LAN replication."""
import base64
import hashlib
import json
import os
import shutil
import socket
import struct
import time

import xbmcgui
import xbmcvfs
from Cryptodome.Hash import SHA256
from Cryptodome.Protocol.DH import key_agreement
from Cryptodome.PublicKey import ECC

from . import duskmate_cloud

MAX_SIGNAL_BYTES = 16 * 1024
SOCKET_TIMEOUT_SECONDS = 30
PAIRING_TTL_SECONDS = 10 * 60


def _b64(value):
    return base64.urlsafe_b64encode(value).decode("ascii").rstrip("=")


def _unb64(value):
    return base64.urlsafe_b64decode(value + "===")


def _status(value):
    xbmcgui.Window(10000).setProperty("Duskmate.Backup.Status", json.dumps(value, separators=(",", ":")))


def _local_ip():
    probe = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        probe.connect(("192.0.2.1", 9))
        return probe.getsockname()[0]
    finally:
        probe.close()


def _send_json(stream, value):
    payload = json.dumps(value, separators=(",", ":")).encode("utf-8")
    if len(payload) > MAX_SIGNAL_BYTES:
        raise ValueError("lan_signal_too_large")
    stream.sendall(struct.pack(">I", len(payload)) + payload)


def _recv_exact(stream, size):
    result = bytearray()
    while len(result) < size:
        block = stream.recv(size - len(result))
        if not block:
            raise ConnectionError("lan_connection_closed")
        result.extend(block)
    return bytes(result)


def _recv_json(stream):
    size = struct.unpack(">I", _recv_exact(stream, 4))[0]
    if size < 2 or size > MAX_SIGNAL_BYTES:
        raise ValueError("lan_signal_invalid")
    return json.loads(_recv_exact(stream, size).decode("utf-8"))


def _shared(private_key, peer_public_b64):
    public = ECC.import_key(_unb64(peer_public_b64))
    return key_agreement(static_priv=private_key, static_pub=public, kdf=lambda secret: SHA256.new(secret).digest())


def _state_folder():
    value = xbmcvfs.translatePath("special://profile/addon_data/script.duskmate.backup/")
    os.makedirs(value, exist_ok=True)
    return value


def _peer_property(operation_id):
    return "Duskmate.Backup.LanPeer.%s" % operation_id


def _cancel_property(operation_id):
    return "Duskmate.Backup.LanCancel.%s" % operation_id


def request_cancel(operation_id):
    if not operation_id:
        raise ValueError("lan_operation_missing")
    xbmcgui.Window(10000).setProperty(_cancel_property(operation_id), "true")


def _check_cancel(operation_id):
    if xbmcgui.Window(10000).getProperty(_cancel_property(operation_id)) == "true":
        raise InterruptedError("lan_cancelled")


def authorize_peer(operation_id, peer_public_b64):
    """Authorize the destination public key returned by the authenticated Worker pairing."""
    if not peer_public_b64:
        raise ValueError("lan_peer_missing")
    # Importing validates that an attacker cannot arm the host with arbitrary text.
    ECC.import_key(_unb64(peer_public_b64))
    xbmcgui.Window(10000).setProperty(_peer_property(operation_id), peer_public_b64)


def prepare_receive(operation_id):
    key = ECC.generate(curve="P-256")
    key_path = os.path.join(_state_folder(), "lan-%s.pem" % operation_id)
    with open(key_path, "wt", encoding="ascii") as stream:
        stream.write(key.export_key(format="PEM", passphrase=None, use_pkcs8=True))
    answer = _b64(key.public_key().export_key(format="DER"))
    _status({"state": "ready", "operation": "lan_receive", "operation_id": operation_id, "answer": answer})
    return answer


def host(operation_id, app_configuration_b64=None, include_addons=True, include_logins=False):
    """Serve exactly one authenticated archive without storing payload bytes in the service."""
    work = duskmate_cloud._temporary_workspace("duskmate-lan-host-")
    server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    server.bind(("0.0.0.0", 0))
    server.listen(1)
    server.settimeout(SOCKET_TIMEOUT_SECONDS)
    private = ECC.generate(curve="P-256")
    offer = {"v": 1, "host": _local_ip(), "port": server.getsockname()[1],
             "public": _b64(private.public_key().export_key(format="DER"))}
    _status({"state": "ready", "operation": "lan_host", "operation_id": operation_id,
             "offer": _b64(json.dumps(offer, separators=(",", ":")).encode("utf-8"))})
    deadline = time.time() + PAIRING_TTL_SECONDS
    encrypted = os.path.join(work, "transfer.dmkb")
    archive = os.path.join(work, "transfer.zip")
    try:
        duskmate_cloud._safe_archive("full", archive, app_configuration_b64, include_addons, include_logins)
        while time.time() < deadline:
            _check_cancel(operation_id)
            try:
                connection, _address = server.accept()
            except socket.timeout:
                continue
            with connection:
                connection.settimeout(SOCKET_TIMEOUT_SECONDS)
                request = _recv_json(connection)
                peer = str(request.get("public") or "")
                expected_peer = xbmcgui.Window(10000).getProperty(_peer_property(operation_id))
                if not expected_peer or peer != expected_peer:
                    _send_json(connection, {"error": "peer_not_authorized"})
                    continue
                if not os.path.isfile(encrypted):
                    duskmate_cloud._encrypt(archive, encrypted, _shared(private, peer))
                total = os.path.getsize(encrypted)
                offset = max(0, min(int(request.get("offset") or 0), total))
                digest = hashlib.sha256()
                with open(encrypted, "rb") as source:
                    for block in iter(lambda: source.read(duskmate_cloud.CHUNK), b""):
                        digest.update(block)
                _send_json(connection, {"size": total, "sha256": digest.hexdigest(), "offset": offset})
                with open(encrypted, "rb") as source:
                    source.seek(offset)
                    sent = offset
                    while sent < total:
                        _check_cancel(operation_id)
                        block = source.read(duskmate_cloud.CHUNK)
                        if not block:
                            break
                        connection.sendall(block)
                        sent += len(block)
                        duskmate_cloud._set_progress("lan_host", "sending", int(100 * sent / total), operation_id)
                if _recv_exact(connection, 1) == b"\x06":
                    _status({"state": "complete", "operation": "lan_host", "operation_id": operation_id,
                             "size_bytes": total, "sha256": digest.hexdigest()})
                    return
        raise TimeoutError("lan_pairing_expired")
    except InterruptedError:
        _status({"state": "cancelled", "operation": "lan_host", "operation_id": operation_id})
        return
    finally:
        xbmcgui.Window(10000).clearProperty(_peer_property(operation_id))
        xbmcgui.Window(10000).clearProperty(_cancel_property(operation_id))
        server.close()
        shutil.rmtree(work, ignore_errors=True)


def receive(operation_id, offer_b64, keep_hardware=True):
    offer = json.loads(_unb64(offer_b64).decode("utf-8"))
    if int(offer.get("v") or 0) != 1:
        raise ValueError("lan_offer_invalid")
    key_path = os.path.join(_state_folder(), "lan-%s.pem" % operation_id)
    with open(key_path, "rt", encoding="ascii") as stream:
        private = ECC.import_key(stream.read())
    public = _b64(private.public_key().export_key(format="DER"))
    partial = os.path.join(_state_folder(), "lan-%s.part" % operation_id)
    offset = os.path.getsize(partial) if os.path.isfile(partial) else 0
    connection = socket.create_connection((str(offer["host"]), int(offer["port"])), SOCKET_TIMEOUT_SECONDS)
    work = duskmate_cloud._temporary_workspace("duskmate-lan-receive-")
    try:
        _check_cancel(operation_id)
        _send_json(connection, {"public": public, "offset": offset})
        metadata = _recv_json(connection)
        if metadata.get("error"):
            raise RuntimeError(str(metadata["error"]))
        total = int(metadata["size"])
        accepted = int(metadata["offset"])
        if accepted != offset:
            offset = accepted
        mode = "ab" if offset else "wb"
        with open(partial, mode) as destination:
            received = offset
            while received < total:
                _check_cancel(operation_id)
                block = connection.recv(min(duskmate_cloud.CHUNK, total - received))
                if not block:
                    raise ConnectionError("lan_connection_closed")
                destination.write(block)
                received += len(block)
                duskmate_cloud._set_progress("lan_receive", "receiving", int(80 * received / total), operation_id)
        digest = hashlib.sha256()
        with open(partial, "rb") as stream:
            for block in iter(lambda: stream.read(duskmate_cloud.CHUNK), b""):
                digest.update(block)
        if digest.hexdigest() != metadata["sha256"]:
            raise ValueError("lan_integrity_failed")
        archive = os.path.join(work, "transfer.zip")
        duskmate_cloud._decrypt(partial, archive, _shared(private, str(offer["public"])))
        app_configuration = duskmate_cloud._app_configuration(archive)
        manifest = duskmate_cloud._restore_archive_with_stopped_addons(archive, keep_hardware)
        connection.sendall(b"\x06")
        status = {"state": "complete", "operation": "lan_receive", "operation_id": operation_id,
                  "manifest": manifest, "restart_required": True}
        if app_configuration:
            status["app_configuration"] = app_configuration
        _status(status)
        os.remove(partial)
        os.remove(key_path)
    except InterruptedError:
        _status({"state": "cancelled", "operation": "lan_receive", "operation_id": operation_id})
        for path in (partial, key_path):
            if os.path.isfile(path):
                os.remove(path)
    finally:
        xbmcgui.Window(10000).clearProperty(_cancel_property(operation_id))
        connection.close()
        shutil.rmtree(work, ignore_errors=True)
