# определение локального ip-адреса и переключение wi-fi сетей на уровне ос
import subprocess
import sys
import socket


class WiFiSystemManager:
    # возвращает локальный ip-адрес сетевого интерфейса
    @staticmethod
    def get_local_ip() -> str:
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
                s.connect(("8.8.8.8", 80))
                return s.getsockname()[0]
        except Exception:
            return "127.0.0.1"

    # переключает wi-fi подключение через nmcli (linux) или netsh (windows)
    @staticmethod
    def switch_wifi_network(ssid: str, password: str = "") -> str:
        ssid = ssid.strip()
        if not ssid:
            return "[wi-fi os] пустой ssid"

        try:
            if sys.platform.startswith("linux"):
                cmd = ["nmcli", "dev", "wifi", "connect", ssid]
                if password:
                    cmd += ["password", password]
                res = subprocess.run(cmd, capture_output=True, text=True, timeout=15)
                if res.returncode == 0:
                    return f"[wi-fi os] подключено к '{ssid}', ip: {WiFiSystemManager.get_local_ip()}"
                return f"[wi-fi os] ошибка nmcli: {res.stderr.strip() or res.stdout.strip()}"

            elif sys.platform.startswith("win"):
                res = subprocess.run(["netsh", "wlan", "connect", f"name={ssid}"], capture_output=True, text=True, timeout=10)
                if res.returncode == 0:
                    return f"[wi-fi os] переключено на '{ssid}'"
                return f"[wi-fi os] ошибка netsh: {res.stderr.strip() or res.stdout.strip()}"

            return "[wi-fi os] платформа не поддерживается"
        except Exception as e:
            return f"[wi-fi os] ошибка смены сети: {e}"
