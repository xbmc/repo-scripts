"""Just enough of a WebSocket client (RFC 6455) for a couple of request/answer messages with
Home Assistant. Kodi doesn't ship a websocket module and we only need a handful of messages,
so this keeps the add-on free of another dependency."""
import base64
import hashlib
import json
import os
import socket
import ssl
import struct
import urllib.parse

from ._closing import watch
from ._http import is_pinned

_GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"
_MAX_MESSAGE = 4 * 1024 * 1024      # nothing we ask for comes close; protects against garbage


class WebSocketError(Exception):
    pass


class MiniWebSocket:
    """ws:// or wss:// URL in, JSON messages in and out. Use as a context manager."""

    def __init__(self, url: str, check_ssl: bool = True, timeout: float = 15, cafile: str = None):
        parts = urllib.parse.urlsplit(url)
        secure = parts.scheme in ("wss", "https")
        host = parts.hostname
        if not host:
            raise WebSocketError("No host in %r" % url)
        port = parts.port or (443 if secure else 80)
        self._buffer = b""
        try:
            sock = socket.create_connection((host, port), timeout=min(timeout, 5))
            if secure:
                pinned = is_pinned(check_ssl)
                context = ssl.create_default_context(cafile=None if pinned else cafile)
                if pinned or not check_ssl:
                    context.check_hostname = False
                    context.verify_mode = ssl.CERT_NONE
                sock = context.wrap_socket(sock, server_hostname=host)
                if pinned and hashlib.sha256(sock.getpeercert(binary_form=True) or b"").hexdigest() != check_ssl:
                    sock.close()
                    raise WebSocketError("Certificate isn't the trusted one (fingerprint mismatch)")
            sock.settimeout(timeout)
        except (OSError, ssl.SSLError, ValueError) as e:        # ValueError: an impossible host name
            raise WebSocketError("Can't connect to %s:%s: %s" % (host, port, e))
        self._sock = watch(sock)
        key = base64.b64encode(os.urandom(16)).decode()
        host_header = host if ":" not in host else "[%s]" % host
        if parts.port:
            host_header += ":%d" % parts.port
        request = ("GET %s HTTP/1.1\r\nHost: %s\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
                   "Sec-WebSocket-Key: %s\r\nSec-WebSocket-Version: 13\r\n\r\n") % (parts.path or "/", host_header, key)
        try:
            self._sock.sendall(request.encode())
            head = self._read_until(b"\r\n\r\n").decode("latin-1")
        except (OSError, ssl.SSLError) as e:
            self.close()
            raise WebSocketError("Handshake failed: %s" % e)
        status_line, _, header_block = head.partition("\r\n")
        status = status_line.split(" ")
        headers = {}
        for line in header_block.split("\r\n"):
            name, sep, value = line.partition(":")
            if sep:
                headers[name.strip().lower()] = value.strip()
        expected = base64.b64encode(hashlib.sha1((key + _GUID).encode()).digest()).decode()
        if len(status) < 2 or status[1] != "101" or headers.get("sec-websocket-accept") != expected:
            self.close()
            raise WebSocketError("Not a websocket answer: %s" % status_line)

    # -- reading -------------------------------------------------------------------------------
    def _read_exact(self, count: int) -> bytes:
        while len(self._buffer) < count:
            chunk = self._sock.recv(65536)
            if not chunk:
                raise WebSocketError("Connection closed")
            self._buffer += chunk
        data, self._buffer = self._buffer[:count], self._buffer[count:]
        return data

    def _read_until(self, delimiter: bytes, limit: int = 65536) -> bytes:
        while delimiter not in self._buffer:
            if len(self._buffer) > limit:
                raise WebSocketError("Header too long")
            chunk = self._sock.recv(4096)
            if not chunk:
                raise WebSocketError("Connection closed")
            self._buffer += chunk
        head, _, self._buffer = self._buffer.partition(delimiter)
        return head

    def recv_json(self):
        message = b""
        try:
            while True:
                b0, b1 = self._read_exact(2)
                opcode, length = b0 & 0x0F, b1 & 0x7F
                if length == 126:
                    length = struct.unpack(">H", self._read_exact(2))[0]
                elif length == 127:
                    length = struct.unpack(">Q", self._read_exact(8))[0]
                if length > _MAX_MESSAGE or len(message) + length > _MAX_MESSAGE:
                    raise WebSocketError("Message too big")
                mask = self._read_exact(4) if b1 & 0x80 else None
                payload = self._read_exact(length)
                if mask:
                    payload = bytes(b ^ mask[i % 4] for i, b in enumerate(payload))
                if opcode == 0x8:
                    raise WebSocketError("Server closed the connection")
                if opcode == 0x9:
                    self._send(0xA, payload)        # answer ping with pong
                    continue
                if opcode == 0xA:
                    continue
                message += payload                  # text (0x1) or continuation (0x0)
                if b0 & 0x80:
                    return json.loads(message.decode("utf-8"))
        except (OSError, ssl.SSLError, ValueError) as e:
            raise WebSocketError("Bad message: %s" % e)

    # -- writing -------------------------------------------------------------------------------
    def _send(self, opcode: int, payload: bytes) -> None:
        header = bytes([0x80 | opcode])
        if len(payload) < 126:
            header += bytes([0x80 | len(payload)])
        elif len(payload) < 65536:
            header += bytes([0x80 | 126]) + struct.pack(">H", len(payload))
        else:
            header += bytes([0x80 | 127]) + struct.pack(">Q", len(payload))
        mask = os.urandom(4)                        # clients must mask what they send
        masked = bytes(b ^ mask[i % 4] for i, b in enumerate(payload))
        try:
            self._sock.sendall(header + mask + masked)
        except (OSError, ssl.SSLError) as e:
            raise WebSocketError("Send failed: %s" % e)

    def send_json(self, message) -> None:
        self._send(0x1, json.dumps(message).encode("utf-8"))

    def close(self) -> None:
        sock, self._sock = getattr(self, "_sock", None), None
        if sock is None:
            return
        try:
            mask = os.urandom(4)
            sock.sendall(bytes([0x88, 0x80]) + mask)
        except (OSError, ssl.SSLError):
            pass
        try:
            sock.close()
        except OSError:
            pass

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()
