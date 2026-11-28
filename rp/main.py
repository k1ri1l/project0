# главный модуль машинки на raspberry pi: связывает stm32, стереокамеру, wi-fi, lora и навигацию
import time
import json
import math
import config
from hardware_stm32 import STM32Worker
from stereo_vision import StereoCameraWorker
from stereo_calibrator import StereoCalibrator
from network_wifi import WiFiServer
from network_lora import RadioManager
from file_manager import FileManager
from wifi_manager import WiFiSystemManager


class RoverServerApp:
    def __init__(self):
        self.files = FileManager(downloads_dir="downloads")
        self.stm = STM32Worker(json_cache_path="telemetry_cache.json", on_obstacle_stop=self.on_emergency_stop)
        self.cam = StereoCameraWorker(snapshots_dir="downloads")
        self.calibrator = StereoCalibrator()
        self.wifi = WiFiServer(on_command_callback=self.handle_incoming_command)
        self.lora = RadioManager(on_receive_callback=self.on_lora_text)

        self.x = 0.0
        self.y = 0.0
        self.target_x = None
        self.target_y = None

    # запускает модули связи, опрос stm32, стереокамеру и главный цикл навигации
    def start(self):
        print("ядро машинки (meshrp) запущено")
        self.stm.start()
        self.cam.start()
        self.lora.scan_ports()
        self.lora.start_auto_rescan()
        self.wifi.start()

        try:
            while True:
                self._navigation_step()
                state_pkt = {
                    "type": "fast_state",
                    "pos": {"x": round(self.x, 1), "y": round(self.y, 1)},
                    "front_mm": self.stm.front_distance_mm,
                    "auto_stopped": self.stm.auto_stopped,
                }
                self.wifi.send_to_pc(state_pkt)
                time.sleep(0.15)
        except KeyboardInterrupt:
            print("\nостановка машинки...")
            self.stm.send_motor_command(2, 0, 0)
            self.stm.stop()
            self.cam.stop()
            self.lora.close_all()

    def on_emergency_stop(self, dist_mm: int):
        self.target_x = None
        self.target_y = None
        alert = {"type": "info", "msg": f"аварийный стоп: препятствие на {dist_mm} мм (< 50 см)"}
        self.wifi.send_to_pc(alert)

    # рассчитывает шаг движения к целевой координате на карте
    def _navigation_step(self):
        if self.target_x is None or self.target_y is None:
            return
        if self.stm.front_distance_mm < getattr(config, "STOP_DISTANCE_MM", 500):
            self.target_x = None
            self.target_y = None
            self.stm.send_motor_command(2, 0, 0)
            return

        dx = self.target_x - self.x
        dy = self.target_y - self.y
        dist = math.hypot(dx, dy)
        if dist < 80.0:
            self.target_x = None
            self.target_y = None
            self.stm.send_motor_command(2, 0, 0)
            return

        spd = getattr(config, "DEFAULT_DRIVE_SPEED", 900)
        self.stm.send_motor_command(1, spd, spd)
        step = min(45.0, dist)
        self.x += (dx / dist) * step
        self.y += (dy / dist) * step

    # обрабатывает входящие команды по wi-fi и lora
    def handle_incoming_command(self, pkt: dict, source: str = "wifi", sender: str = "^all"):
        cmd = pkt.get("cmd")

        if cmd == "DRIVE":
            self.target_x = self.target_y = None
            self.stm.send_motor_command(1, int(pkt.get("L", 0)), int(pkt.get("R", 0)))

        elif cmd == "STOP":
            self.target_x = self.target_y = None
            self.stm.send_motor_command(2, 0, 0)

        elif cmd == "TEST_DRV":
            self.target_x = self.target_y = None
            self.stm.send_motor_command(5, 0, 0)
            resp = {"type": "sensor_response", "sensor": "drivers", "data": self.stm.get_sensor_payload("drivers")}
            self._reply(resp, source, sender)

        elif cmd == "GOTO":
            self.target_x = float(pkt.get("x", 0.0))
            self.target_y = float(pkt.get("y", 0.0))

        elif cmd == "GET_SENSOR":
            s_key = pkt.get("sensor", "all")
            if s_key == "camera":
                data = self.cam.compute_stereo_telemetry()
            else:
                data = self.stm.get_sensor_payload(s_key)
                if s_key == "all":
                    data["camera"] = self.cam.compute_stereo_telemetry()
            resp = {"type": "sensor_response", "sensor": s_key, "data": data}
            self._reply(resp, source, sender)

        elif cmd == "CALIB_STEP":
            action = pkt.get("action", "capture")
            if action == "reset":
                self.calibrator.reset()
                res = {"ok": True, "msg": "счетчик кадров калибровки сброшен"}
            elif action == "compute":
                res = self.calibrator.compute_and_save()
                if res.get("ok"):
                    self.cam.load_calibration()
            else:
                img_l, img_r = self.cam.get_latest_pair()
                res = self.calibrator.add_stereo_pair(img_l, img_r)
            self._reply({"type": "sensor_response", "sensor": "stereo_calibrator", "data": res}, source, sender)

        elif cmd == "SNAP_CAM":
            snap_path = self.cam.save_stereo_snapshot()
            if snap_path and source == "wifi":
                chunks = self.files.slice_file(snap_path, via_wifi=True)
                for c in chunks:
                    self.wifi.send_to_pc({"type": "chunk", "data": c})
            else:
                msg = "снимок сохранен на малинке" if snap_path else "стереокамера недоступна"
                self._reply({"type": "info", "msg": msg}, source, sender)

        elif cmd == "SET_WIFI":
            msg = WiFiSystemManager.switch_wifi_network(pkt.get("ssid", ""), pkt.get("password", ""))
            self._reply({"type": "info", "msg": msg}, source, sender)

        elif cmd == "CHUNK":
            res = self.files.process_chunk(pkt.get("data", ""))
            if res and res["type"] == "msg":
                print(f"[сообщение]: {res['text']}")

    def _reply(self, resp_dict: dict, source: str, sender: str):
        if source == "wifi" and self.wifi.send_to_pc(resp_dict):
            return
        self.lora.send_raw_text(json.dumps(resp_dict, ensure_ascii=False, separators=(",", ":")), target=sender)

    def on_lora_text(self, text: str, sender: str, snr: float):
        if text.startswith(("CM|", "CD|")):
            res = self.files.process_chunk(text)
            if res and res["type"] == "msg":
                print(f"[lora сообщение от {sender}]: {res['text']}")
            return

        if text.startswith("{") and text.endswith("}"):
            try:
                self.handle_incoming_command(json.loads(text), source="lora", sender=sender)
            except Exception:
                pass


if __name__ == "__main__":
    RoverServerApp().start()
