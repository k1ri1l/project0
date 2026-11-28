# этот файл поднимает websocket и http шлюз на порту 8000 для подключения сайта/приложения
import asyncio
import base64
import hashlib
import json
import struct
import threading
import config


WS_GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"


class WebSocketGateway:
    def __init__(self, on_command_callback=None, get_status_callback=None):
        self.port = getattr(config, "WS_PORT", 8000)
        self.on_command_callback = on_command_callback
        self.get_status_callback = get_status_callback

        self._loop = None
        self._clients: set[asyncio.StreamWriter] = set()
        self._running = False

    def start(self):
        if self._running:
            return
        self._running = True
        threading.Thread(target=self._thread_entry, daemon=True).start()

    def _thread_entry(self):
        self._loop = asyncio.new_event_loop()
        asyncio.set_event_loop(self._loop)
        try:
            self._loop.run_until_complete(self._serve())
        except Exception as e:
            print(f"[websocket шлюз ошибка]: {e}")

    async def _serve(self):
        server = await asyncio.start_server(self._handle_connection, "0.0.0.0", self.port)
        print(f"[websocket/http шлюз] порт {self.port} (ws://<ip>:{self.port}/ws)")
        async with server:
            await server.serve_forever()

    # рассылает телеметрию всем открытым вкладкам сайта
    def broadcast(self, pkt: dict):
        if not self._loop or not self._clients:
            return
        raw_text = json.dumps(pkt, ensure_ascii=False, separators=(",", ":"))
        frame = self._encode_ws_text(raw_text)
        self._loop.call_soon_threadsafe(self._schedule_broadcast, frame)

    def _schedule_broadcast(self, frame: bytes):
        dead = []
        for w in list(self._clients):
            if w.is_closing():
                dead.append(w)
                continue
            try:
                w.write(frame)
            except Exception:
                dead.append(w)
        for d in dead:
            self._clients.discard(d)

    @staticmethod
    def _encode_ws_text(text: str) -> bytes:
        payload = text.encode("utf-8")
        length = len(payload)
        if length <= 125:
            header = struct.pack("!BB", 0x81, length)
        elif length <= 65535:
            header = struct.pack("!BBH", 0x81, 126, length)
        else:
            header = struct.pack("!BBQ", 0x81, 127, length)
        return header + payload

    # принимает websocket или обычный http запрос от сайта
    async def _handle_connection(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter):
        peer = writer.get_extra_info("peername")
        peer_ip = peer[0] if peer else "web_client"

        try:
            raw_head = await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), timeout=5.0)
        except Exception:
            writer.close()
            return

        lines = raw_head.decode("utf-8", errors="ignore").split("\r\n")
        if not lines or not lines[0]:
            writer.close()
            return

        req_parts = lines[0].split(" ")
        method = req_parts[0].upper() if len(req_parts) >= 1 else "GET"
        path = req_parts[1] if len(req_parts) >= 2 else "/"

        headers = {}
        for ln in lines[1:]:
            if ":" in ln:
                k, v = ln.split(":", 1)
                headers[k.strip().lower()] = v.strip()

        if headers.get("upgrade", "").lower() == "websocket" and "sec-websocket-key" in headers:
            ws_key = headers["sec-websocket-key"]
            accept_token = base64.b64encode(
                hashlib.sha1((ws_key + WS_GUID).encode("ascii")).digest()
            ).decode("ascii")

            handshake = (
                "HTTP/1.1 101 Switching Protocols\r\n"
                "Upgrade: websocket\r\n"
                "Connection: Upgrade\r\n"
                f"Sec-WebSocket-Accept: {accept_token}\r\n\r\n"
            )
            writer.write(handshake.encode("ascii"))
            await writer.drain()

            self._clients.add(writer)
            print(f"[websocket] подключен сайт: {peer_ip}")
            await self._ws_read_loop(reader, writer, peer_ip)
            return

        content_len = int(headers.get("content-length", "0"))
        body_bytes = await reader.readexactly(content_len) if content_len > 0 else b""
        await self._handle_http_request(method, path, body_bytes, writer, peer_ip)

    # обрабатывает http api (/api/sensors и /api/cmd)
    async def _handle_http_request(self, method: str, path: str, body: bytes, writer: asyncio.StreamWriter, peer_ip: str):
        cors = (
            "Access-Control-Allow-Origin: *\r\n"
            "Access-Control-Allow-Methods: GET, POST, OPTIONS\r\n"
            "Access-Control-Allow-Headers: Content-Type\r\n"
        )

        if method == "OPTIONS":
            writer.write(f"HTTP/1.1 204 No Content\r\n{cors}Content-Length: 0\r\n\r\n".encode("ascii"))
            await writer.drain()
            writer.close()
            return

        payload_obj = {"status": "ok"}
        status_line = "200 OK"

        if path.startswith("/api/sensors") and self.get_status_callback:
            payload_obj = self.get_status_callback("all")
        elif path.startswith("/api/cmd") and method == "POST":
            try:
                cmd_dict = json.loads(body.decode("utf-8"))
                if self.on_command_callback:
                    self.on_command_callback(cmd_dict, source="web", sender=peer_ip)
                payload_obj = {"status": "accepted", "cmd": cmd_dict.get("cmd")}
            except Exception as e:
                status_line = "400 Bad Request"
                payload_obj = {"error": str(e)}
        else:
            payload_obj = {
                "service": "rover gateway",
                "ws": f"ws://<ip>:{self.port}/ws",
                "sensors": f"http://<ip>:{self.port}/api/sensors",
                "cmd": f"http://<ip>:{self.port}/api/cmd",
            }

        resp_body = json.dumps(payload_obj, ensure_ascii=False).encode("utf-8")
        resp_head = (
            f"HTTP/1.1 {status_line}\r\n"
            f"{cors}"
            "Content-Type: application/json; charset=utf-8\r\n"
            f"Content-Length: {len(resp_body)}\r\n"
            "Connection: close\r\n\r\n"
        ).encode("ascii")
        writer.write(resp_head + resp_body)
        await writer.drain()
        writer.close()

    async def _ws_read_loop(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter, peer_ip: str):
        try:
            while self._running:
                hdr = await reader.readexactly(2)
                b1, b2 = hdr[0], hdr[1]
                opcode = b1 & 0x0F
                masked = bool(b2 & 0x80)
                length = b2 & 0x7F

                if length == 126:
                    length = struct.unpack("!H", await reader.readexactly(2))[0]
                elif length == 127:
                    length = struct.unpack("!Q", await reader.readexactly(8))[0]

                mask_key = await reader.readexactly(4) if masked else b""
                data = await reader.readexactly(length) if length > 0 else b""

                if masked and data:
                    data = bytes(b ^ mask_key[i % 4] for i, b in enumerate(data))

                if opcode == 0x8:
                    break
                elif opcode == 0x9:
                    writer.write(struct.pack("!BB", 0x8A, len(data)) + data)
                    await writer.drain()
                elif opcode == 0x1:
                    text = data.decode("utf-8", errors="ignore").strip()
                    if text:
                        pkt = json.loads(text)
                        if self.on_command_callback:
                            self.on_command_callback(pkt, source="web", sender=peer_ip)
        except Exception:
            pass
        finally:
            self._clients.discard(writer)
            try:
                writer.close()
            except Exception:
                pass
            print(f"[websocket] сайт отключился: {peer_ip}")
