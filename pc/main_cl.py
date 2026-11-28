# консольный интерфейс (cli) для управления машинкой из терминала
import os
import json
import config
from network_wifi import WiFiClient
from network_lora import RadioManager
from file_manager import FileManager
from wifi_manager import WiFiSystemManager
from ssh_manager import SSHManager


class RoverControlCLI:
    def __init__(self):
        self.mode = getattr(config, "TRANSPORT_MODE", "AUTO")
        self.files = FileManager(downloads_dir="downloads")
        self.lora = RadioManager(on_receive_callback=self.on_lora_rx)
        self.wifi = WiFiClient(
            on_packet_callback=self.on_wifi_rx,
            on_status_change=self.on_wifi_status,
            on_ip_discovered=self.on_ip_found,
        )

    def start(self):
        print("консольный пульт машинки запущен")
        self.lora.scan_ports()
        self.lora.start_auto_rescan()
        self.wifi.discover_rover_ip()
        if self.mode in ("AUTO", "WIFI"):
            self.wifi.connect_once()
        self.print_help()
        self.repl()

    @staticmethod
    def print_help():
        print("\nкоманды:")
        print("  w / s / a / d / стоп          - движение вперед, назад, влево, вправо, стоп")
        print("  /goto <x> <y>                 - задать координаты поездки (мм)")
        print("  /sensor <all|imu|us|ir|drv>   - запросить данные датчиков из json-кэша")
        print("  /test_drv                     - физический тест 4 моторов через гироскоп")
        print("  /cam                          - глубина со стереокамеры")
        print("  /calib <cap|calc|reset>       - калибровка стереопары по шахматной доске")
        print("  /msg <текст>                  - отправить сообщение чанками")
        print("  /file <путь>                  - отправить файл чанками")
        print("  /mode <auto|wifi|lora>        - переключить канал связи")
        print("  /ip <ip_адрес>                - задать ip малинки и подключиться")
        print("  /find_ip                      - найти ip машинки в сети")
        print("  /wifi <ssid> [пароль]         - сменить wi-fi на пк")
        print("  /rpi_wifi <ssid> [пароль]     - сменить wi-fi на малинке")
        print("  /nodes                        - список портов и нод-получателей")
        print("  /ssh_start                    - перезапустить сервер на малинке по ssh")
        print("  /exit                         - выход\n")

    def _use_wifi(self) -> bool:
        if self.mode == "WIFI":
            return True
        if self.mode == "LORA":
            return False
        return self.wifi.is_connected

    def send_pkt(self, pkt: dict):
        if self._use_wifi():
            if self.wifi.send_json(pkt):
                return
            if self.mode == "WIFI":
                print("[ошибка] нет связи по wi-fi")
                return
        self.lora.send_raw_text(json.dumps(pkt, ensure_ascii=False, separators=(",", ":")))

    def on_wifi_status(self, state: bool, ip: str, reason: str):
        print(f"\n[wi-fi] {ip}: {'онлайн' if state else 'офлайн'} ({reason})")

    def on_ip_found(self, ip: str):
        print(f"\n[автопоиск ip] найдена малинка: {ip}")
        if self.mode in ("AUTO", "WIFI") and not self.wifi.is_connected:
            self.wifi.connect_once()

    def on_wifi_rx(self, pkt: dict):
        t = pkt.get("type")
        if t == "sensor_response":
            print(f"\n[датчик {pkt.get('sensor')}]:\n{json.dumps(pkt.get('data'), ensure_ascii=False, indent=2)}")
        elif t == "chunk":
            res = self.files.process_chunk(pkt.get("data", ""))
            if res and res["type"] == "msg":
                print(f"\n[сообщение wi-fi]: {res['text']}")
        elif t == "fast_state" and pkt.get("auto_stopped"):
            print(f"\n[стоп] препятствие на {pkt.get('front_mm')} мм (< 50 см)")

    def on_lora_rx(self, text: str, sender: str, snr: float):
        if text.startswith(("CM|", "CD|")):
            res = self.files.process_chunk(text)
            if res and res["type"] == "msg":
                print(f"\n[lora сообщение от {sender}]: {res['text']}")
            return
        print(f"\n[lora от {sender} (snr {snr})]: {text}")

    def repl(self):
        spd = getattr(config, "DEFAULT_DRIVE_SPEED", 900)
        t_spd = getattr(config, "DEFAULT_TURN_SPEED", 650)

        while True:
            try:
                line = input(">> ").strip()
                if not line:
                    continue
                low = line.lower()

                if low in ("w", "вперед", "forward"):
                    self.send_pkt({"cmd": "DRIVE", "dir": "FORWARD", "L": spd, "R": spd})
                elif low in ("s", "назад", "backward"):
                    self.send_pkt({"cmd": "DRIVE", "dir": "BACKWARD", "L": -spd, "R": -spd})
                elif low in ("a", "влево", "left"):
                    self.send_pkt({"cmd": "DRIVE", "dir": "LEFT", "L": -t_spd, "R": t_spd})
                elif low in ("d", "вправо", "right"):
                    self.send_pkt({"cmd": "DRIVE", "dir": "RIGHT", "L": t_spd, "R": -t_spd})
                elif low in ("q", "стоп", "stop"):
                    self.send_pkt({"cmd": "STOP"})
                elif low == "/exit":
                    self.wifi.disconnect()
                    self.lora.close_all()
                    break
                elif low == "/help":
                    self.print_help()
                elif low.startswith("/mode "):
                    m = line.split(maxsplit=1)[1].upper()
                    if m in ("AUTO", "WIFI", "LORA"):
                        self.mode = m
                        print(f"[режим] {self.mode.lower()}")
                        if m == "LORA":
                            self.wifi.disconnect()
                        elif not self.wifi.is_connected:
                            self.wifi.connect_once()
                elif low.startswith("/ip "):
                    self.wifi.set_target_ip(line.split(maxsplit=1)[1], reconnect=True)
                elif low == "/find_ip":
                    self.wifi.discover_rover_ip()
                elif low.startswith("/wifi "):
                    parts = line.split()
                    print(WiFiSystemManager.switch_wifi_network(parts[1], parts[2] if len(parts) > 2 else ""))
                elif low.startswith("/rpi_wifi "):
                    parts = line.split()
                    self.send_pkt({"cmd": "SET_WIFI", "ssid": parts[1], "password": parts[2] if len(parts) > 2 else ""})
                elif low == "/nodes":
                    print(f"[lora порты]: {self.lora.scan_ports()}")
                    print(f"[получатели]: {self.lora.get_discovered_recipients()}")
                elif low.startswith("/sensor"):
                    parts = line.split()
                    s_key = parts[1].lower() if len(parts) > 1 else "all"
                    mapping = {"us": "ultrasonic", "drv": "drivers", "imu": "imu", "ir": "ir", "all": "all"}
                    self.send_pkt({"cmd": "GET_SENSOR", "sensor": mapping.get(s_key, s_key)})
                elif low == "/test_drv":
                    self.send_pkt({"cmd": "TEST_DRV"})
                elif low == "/cam":
                    self.send_pkt({"cmd": "GET_SENSOR", "sensor": "camera"})
                elif low.startswith("/calib"):
                    parts = line.split()
                    act_map = {"cap": "capture", "calc": "compute", "reset": "reset"}
                    act = act_map.get(parts[1].lower(), "capture") if len(parts) > 1 else "capture"
                    self.send_pkt({"cmd": "CALIB_STEP", "action": act})
                elif low.startswith("/goto "):
                    parts = line.split()
                    if len(parts) == 3:
                        self.send_pkt({"cmd": "GOTO", "x": float(parts[1]), "y": float(parts[2])})
                elif low.startswith("/msg "):
                    via_w = self._use_wifi()
                    chunks = self.files.slice_text(line.split(maxsplit=1)[1], via_wifi=via_w)
                    if via_w:
                        for c in chunks:
                            self.wifi.send_json({"cmd": "CHUNK", "data": c})
                    else:
                        self.lora.send_chunks(chunks)
                elif low.startswith("/file "):
                    fpath = line.split(maxsplit=1)[1]
                    if os.path.exists(fpath):
                        via_w = self._use_wifi()
                        chunks = self.files.slice_file(fpath, via_wifi=via_w)
                        if via_w:
                            for c in chunks:
                                self.wifi.send_json({"cmd": "CHUNK", "data": c})
                        else:
                            self.lora.send_chunks(chunks)
                    else:
                        print("[ошибка] файл не найден")
                elif low == "/ssh_start":
                    SSHManager.start_rover_service(print, lambda: self.wifi.connect_once())
                else:
                    print("неизвестная команда")
            except (KeyboardInterrupt, EOFError):
                break


if __name__ == "__main__":
    RoverControlCLI().start()
