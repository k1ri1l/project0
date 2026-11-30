import os
import json
import time
import numpy as np

try:
    import cv2
    CV2_AVAILABLE = True
except ImportError:
    CV2_AVAILABLE = False


class StereoCalibrator:
    """
    Классический конвейер калибровки стереопары OpenCV по шахматной доске:
    1. Разделение стереокадра (side-by-side) или захват с двух камер.
    2. Поиск внутренних углов шахматной доски: cv2.findChessboardCorners + cv2.cornerSubPix.
    3. Отрисовка цветной сетки углов поверх кадра: cv2.drawChessboardCorners.
    4. Индивидуальная калибровка левого и правого объективов: cv2.calibrateCamera (матрицы K1, K2 и дисторсия D1, D2).
    5. Взаимная стереокалибровка: cv2.stereoCalibrate (матрица поворота R, вектор сдвига T, E, F, ошибка RMSE).
    6. Стереоректификация: cv2.stereoRectify (матрицы R1, R2, P1, P2 и матрица диспаратности Q для 3D-карты глубины).
    """

    def __init__(self, cols: int = 9, rows: int = 6, square_size_mm: float = 25.0, save_dir: str = "stereo_calib_frames"):
        self.cols = int(cols)               # Число внутренних углов по горизонтали (обычно 9)
        self.rows = int(rows)               # Число внутренних углов по вертикали (обычно 6)
        self.square_size_mm = float(square_size_mm)
        self.save_dir = save_dir
        os.makedirs(self.save_dir, exist_ok=True)

        self.obj_points = []   # 3D-координаты углов в системе шахматной доски
        self.img_points_l = [] # 2D-координаты углов на левом кадре
        self.img_points_r = [] # 2D-координаты углов на правом кадре
        self.image_size = None # (width, height) одного объектива
        self.last_result = None

    def set_board_params(self, cols: int, rows: int, square_size_mm: float):
        if (cols != self.cols or rows != self.rows or abs(square_size_mm - self.square_size_mm) > 1e-3):
            self.reset_samples()
        self.cols = int(cols)
        self.rows = int(rows)
        self.square_size_mm = float(square_size_mm)

    def reset_samples(self):
        self.obj_points.clear()
        self.img_points_l.clear()
        self.img_points_r.clear()
        self.image_size = None

    def _build_object_grid(self) -> np.ndarray:
        objp = np.zeros((self.rows * self.cols, 3), np.float32)
        objp[:, :2] = np.mgrid[0:self.cols, 0:self.rows].T.reshape(-1, 2)
        objp *= self.square_size_mm
        return objp

    @staticmethod
    def split_stereo_frame(frame: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        """Разделяет горизонтальную стереопару (Left | Right) на два отдельных кадра."""
        h, w = frame.shape[:2]
        mid = w // 2
        return frame[:, :mid].copy(), frame[:, mid:].copy()

    def detect_and_annotate(self, left_bgr: np.ndarray, right_bgr: np.ndarray) -> dict:
        """
        Ищет шахматную доску на обоих кадрах и рисует цветную разметку углов.
        Возвращает dict с аннотированным кадром, статусом found_both и уточненными углами.
        """
        if not CV2_AVAILABLE:
            return {"found_both": False, "found_l": False, "found_r": False, "annotated": left_bgr}

        h, w = left_bgr.shape[:2]
        self.image_size = (w, h)
        pattern_size = (self.cols, self.rows)

        gray_l = cv2.cvtColor(left_bgr, cv2.COLOR_BGR2GRAY)
        gray_r = cv2.cvtColor(right_bgr, cv2.COLOR_BGR2GRAY)

        flags = cv2.CALIB_CB_ADAPTIVE_THRESH + cv2.CALIB_CB_NORMALIZE_IMAGE + cv2.CALIB_CB_FAST_CHECK
        ret_l, corners_l = cv2.findChessboardCorners(gray_l, pattern_size, flags)
        ret_r, corners_r = cv2.findChessboardCorners(gray_r, pattern_size, flags)

        vis_l = left_bgr.copy()
        vis_r = right_bgr.copy()
        criteria = (cv2.TERM_CRITERIA_EPS + cv2.TERM_CRITERIA_MAX_ITER, 30, 0.001)

        if ret_l:
            corners_l = cv2.cornerSubPix(gray_l, corners_l, (11, 11), (-1, -1), criteria)
            cv2.drawChessboardCorners(vis_l, pattern_size, corners_l, ret_l)

        if ret_r:
            corners_r = cv2.cornerSubPix(gray_r, corners_r, (11, 11), (-1, -1), criteria)
            cv2.drawChessboardCorners(vis_r, pattern_size, corners_r, ret_r)

        found_both = bool(ret_l and ret_r)
        combined = np.hstack([vis_l, vis_r])

        # Зеленая рамка по периметру, если доска поймана обеими камерами одновременно
        border_color = (0, 220, 0) if found_both else ((0, 180, 255) if (ret_l or ret_r) else (0, 0, 220))
        cv2.rectangle(combined, (2, 2), (combined.shape[1] - 3, combined.shape[0] - 3), border_color, 4)

        return {
            "found_both": found_both,
            "found_l": bool(ret_l),
            "found_r": bool(ret_r),
            "corners_l": corners_l if ret_l else None,
            "corners_r": corners_r if ret_r else None,
            "annotated": combined,
        }

    def add_calibration_pair(self, left_bgr: np.ndarray, right_bgr: np.ndarray, det: dict | None = None) -> tuple[bool, int]:
        """Сохраняет калибровочную стереопару в память и на диск."""
        if det is None:
            det = self.detect_and_annotate(left_bgr, right_bgr)
        if not det.get("found_both"):
            return False, len(self.obj_points)

        self.obj_points.append(self._build_object_grid())
        self.img_points_l.append(det["corners_l"])
        self.img_points_r.append(det["corners_r"])

        idx = len(self.obj_points)
        cv2.imwrite(os.path.join(self.save_dir, f"left_{idx:02d}.png"), left_bgr)
        cv2.imwrite(os.path.join(self.save_dir, f"right_{idx:02d}.png"), right_bgr)
        return True, idx

    def compute_calibration(self, out_json: str = "stereo_calibration.json") -> dict:
        """Выполняет полную калибровку стереопары и возвращает метрики качества (RMSE, стереобазу T)."""
        if not CV2_AVAILABLE:
            return {"ok": False, "error": "Библиотека opencv-python не установлена."}
        if len(self.obj_points) < 5:
            return {"ok": False, "error": f"Недостаточно снимков: {len(self.obj_points)} (нужно минимум 5, лучше 10–15)."}

        criteria = (cv2.TERM_CRITERIA_EPS + cv2.TERM_CRITERIA_MAX_ITER, 100, 1e-5)

        # 1. Внутренняя калибровка левой и правой камер
        rms_l, mtx_l, dist_l, _, _ = cv2.calibrateCamera(
            self.obj_points, self.img_points_l, self.image_size, None, None
        )
        rms_r, mtx_r, dist_r, _, _ = cv2.calibrateCamera(
            self.obj_points, self.img_points_r, self.image_size, None, None
        )

        # 2. Стереокалибровка (поворот R и сдвиг T между камерами)
        stereo_flags = cv2.CALIB_FIX_INTRINSIC
        rms_stereo, mtx_l, dist_l, mtx_r, dist_r, R, T, E, F = cv2.stereoCalibrate(
            self.obj_points,
            self.img_points_l,
            self.img_points_r,
            mtx_l,
            dist_l,
            mtx_r,
            dist_r,
            self.image_size,
            criteria=criteria,
            flags=stereo_flags,
        )

        # 3. Стереоректификация и матрица Q для построения 3D-карты глубины OpenCV
        R1, R2, P1, P2, Q, roi1, roi2 = cv2.stereoRectify(
            mtx_l, dist_l, mtx_r, dist_r, self.image_size, R, T, alpha=0
        )

        baseline_mm = float(np.linalg.norm(T))
        result = {
            "ok": True,
            "timestamp": time.strftime("%Y-%m-%d %H:%M:%S"),
            "pairs_count": len(self.obj_points),
            "board": {"cols": self.cols, "rows": self.rows, "square_size_mm": self.square_size_mm},
            "image_size": list(self.image_size),
            "rmse_left": round(float(rms_l), 4),
            "rmse_right": round(float(rms_r), 4),
            "rmse_stereo": round(float(rms_stereo), 4),
            "baseline_mm": round(baseline_mm, 2),
            "K1": mtx_l.tolist(),
            "D1": dist_l.tolist(),
            "K2": mtx_r.tolist(),
            "D2": dist_r.tolist(),
            "R": R.tolist(),
            "T": T.tolist(),
            "R1": R1.tolist(),
            "R2": R2.tolist(),
            "P1": P1.tolist(),
            "P2": P2.tolist(),
            "Q": Q.tolist(),
        }
        self.last_result = result
        with open(out_json, "w", encoding="utf-8") as f:
            json.dump(result, f, ensure_ascii=False, indent=2)
        return result
