# фоновый захват стереопары, ректификация по калибровке и расчет карты глубины sgbm
import os
import json
import time
import threading
import config

try:
    import cv2
    import numpy as np
    CV2_AVAILABLE = True
except ImportError:
    CV2_AVAILABLE = False


class StereoCameraWorker:
    def __init__(self, snapshots_dir: str = "downloads"):
        self.snapshots_dir = snapshots_dir
        os.makedirs(self.snapshots_dir, exist_ok=True)

        self.mode = getattr(config, "CAM_MODE", "SIDE_BY_SIDE")
        self.left_id = getattr(config, "CAM_LEFT_ID", 0)
        self.right_id = getattr(config, "CAM_RIGHT_ID", 2)
        self.width = getattr(config, "CAM_WIDTH", 1280)
        self.height = getattr(config, "CAM_HEIGHT", 480)
        self.baseline_mm = float(getattr(config, "STEREO_BASELINE_MM", 60.0))
        self.focal_px = float(getattr(config, "STEREO_FOCAL_PX", 350.0))
        self.calib_file = getattr(config, "CALIB_FILE", "stereo_calib.json")

        self.running = False
        self._lock = threading.Lock()
        self._latest_left = None
        self._latest_right = None
        self._fps = 0.0
        self._cam_online = False

        self._map_l1 = self._map_l2 = None
        self._map_r1 = self._map_r2 = None
        self.is_calibrated = False

        if CV2_AVAILABLE:
            self.stereo_matcher = cv2.StereoSGBM_create(
                minDisparity=1,
                numDisparities=64,
                blockSize=7,
                P1=8 * 1 * 7 ** 2,
                P2=32 * 1 * 7 ** 2,
                disp12MaxDiff=1,
                uniquenessRatio=10,
                speckleWindowSize=50,
                speckleRange=2,
                mode=cv2.STEREO_SGBM_MODE_SGBM_3WAY,
            )
            self.load_calibration()

    # загружает матрицы ректификации из stereo_calib.json при наличии файла
    def load_calibration(self) -> bool:
        if not CV2_AVAILABLE or not os.path.exists(self.calib_file):
            self.is_calibrated = False
            return False
        try:
            with open(self.calib_file, "r", encoding="utf-8") as f:
                d = json.load(f)
            w, h = d["image_size"]
            mtx_l = np.array(d["mtx_l"], dtype=np.float64)
            dist_l = np.array(d["dist_l"], dtype=np.float64)
            mtx_r = np.array(d["mtx_r"], dtype=np.float64)
            dist_r = np.array(d["dist_r"], dtype=np.float64)
            R1 = np.array(d["R1"], dtype=np.float64)
            R2 = np.array(d["R2"], dtype=np.float64)
            P1 = np.array(d["P1"], dtype=np.float64)
            P2 = np.array(d["P2"], dtype=np.float64)

            self._map_l1, self._map_l2 = cv2.initUndistortRectifyMap(mtx_l, dist_l, R1, P1, (w, h), cv2.CV_16SC2)
            self._map_r1, self._map_r2 = cv2.initUndistortRectifyMap(mtx_r, dist_r, R2, P2, (w, h), cv2.CV_16SC2)
            self.baseline_mm = float(d.get("baseline_mm", self.baseline_mm))
            self.focal_px = float(d.get("focal_px", self.focal_px))
            self.is_calibrated = True
            print(f"[стереокамера] загружена калибровка (base={self.baseline_mm} мм, f={self.focal_px} px)")
            return True
        except Exception as e:
            print(f"[стереокамера] ошибка загрузки калибровки: {e}")
            self.is_calibrated = False
            return False

    def start(self):
        if not CV2_AVAILABLE or self.running:
            return
        self.running = True
        threading.Thread(target=self._capture_loop, daemon=True).start()

    def stop(self):
        self.running = False

    def _capture_loop(self):
        cap_l = cv2.VideoCapture(self.left_id)
        cap_l.set(cv2.CAP_PROP_FRAME_WIDTH, self.width)
        cap_l.set(cv2.CAP_PROP_FRAME_HEIGHT, self.height)
        cap_l.set(cv2.CAP_PROP_BUFFERSIZE, 1)

        cap_r = None
        if self.mode == "DUAL":
            cap_r = cv2.VideoCapture(self.right_id)
            cap_r.set(cv2.CAP_PROP_FRAME_WIDTH, self.width // 2)
            cap_r.set(cv2.CAP_PROP_FRAME_HEIGHT, self.height)
            cap_r.set(cv2.CAP_PROP_BUFFERSIZE, 1)

        t_prev = time.perf_counter()

        while self.running:
            ok_l, frame_l = cap_l.read()
            if not ok_l or frame_l is None:
                self._cam_online = False
                time.sleep(1.0)
                continue

            if self.mode == "SIDE_BY_SIDE":
                mid = frame_l.shape[1] // 2
                left_img, right_img = frame_l[:, :mid], frame_l[:, mid:]
            else:
                ok_r, right_img = cap_r.read() if cap_r else (False, None)
                if not ok_r or right_img is None:
                    self._cam_online = False
                    time.sleep(0.5)
                    continue
                left_img = frame_l

            now = time.perf_counter()
            dt = now - t_prev
            t_prev = now

            with self._lock:
                self._latest_left = left_img
                self._latest_right = right_img
                self._fps = round(1.0 / max(dt, 0.001), 1)
                self._cam_online = True

            time.sleep(0.015)

        cap_l.release()
        if cap_r:
            cap_r.release()

    # возвращает текущую сырую стереопару кадров
    def get_latest_pair(self):
        with self._lock:
            if not self._cam_online or self._latest_left is None or self._latest_right is None:
                return None, None
            return self._latest_left.copy(), self._latest_right.copy()

    # вычисляет дистанции по левому, центральному и правому секторам кадра
    def compute_stereo_telemetry(self) -> dict:
        if not CV2_AVAILABLE:
            return {"error": "opencv не установлен"}

        img_l, img_r = self.get_latest_pair()
        if img_l is None:
            return {"error": "стереокамера не подключена"}

        t0 = time.perf_counter()
        if self.is_calibrated and self._map_l1 is not None:
            img_l = cv2.remap(img_l, self._map_l1, self._map_l2, cv2.INTER_LINEAR)
            img_r = cv2.remap(img_r, self._map_r1, self._map_r2, cv2.INTER_LINEAR)

        gray_l = cv2.cvtColor(cv2.resize(img_l, (320, 240)), cv2.COLOR_BGR2GRAY)
        gray_r = cv2.cvtColor(cv2.resize(img_r, (320, 240)), cv2.COLOR_BGR2GRAY)

        disp = self.stereo_matcher.compute(gray_l, gray_r).astype(np.float32) / 16.0
        roi = disp[60:180, 64:310]
        third = roi.shape[1] // 3

        sectors = {
            "left_zone_mm": roi[:, :third],
            "center_zone_mm": roi[:, third : 2 * third],
            "right_zone_mm": roi[:, 2 * third :],
        }

        distances_mm = {}
        eff_focal = self.focal_px * (320.0 / max(img_l.shape[1], 1))

        for name, zone in sectors.items():
            valid = zone[zone > 1.5]
            if valid.size > 20:
                top_disp = float(np.percentile(valid, 85))
                distances_mm[name] = min(int((self.baseline_mm * eff_focal) / top_disp), 10000)
            else:
                distances_mm[name] = -1

        return {
            "stereo_cam": {
                "status": "ONLINE",
                "calibrated": self.is_calibrated,
                "fps": self._fps,
                "baseline_mm": self.baseline_mm,
                "focal_px": self.focal_px,
                "depth_sectors": distances_mm,
                "compute_ms": round((time.perf_counter() - t0) * 1000.0, 2),
            }
        }

    # сохраняет склеенный кадр стереопары на диск
    def save_stereo_snapshot(self) -> str:
        img_l, img_r = self.get_latest_pair()
        if img_l is None:
            return ""
        if self.is_calibrated and self._map_l1 is not None:
            img_l = cv2.remap(img_l, self._map_l1, self._map_l2, cv2.INTER_LINEAR)
            img_r = cv2.remap(img_r, self._map_r1, self._map_r2, cv2.INTER_LINEAR)
        path = os.path.join(self.snapshots_dir, "stereo_snap.jpg")
        cv2.imwrite(path, np.hstack((img_l, img_r)), [int(cv2.IMWRITE_JPEG_QUALITY), 85])
        return path
