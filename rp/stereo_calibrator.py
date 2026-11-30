# калибровка стереопары по шахматной доске и сохранение матриц ректификации в json
import os
import json
import time
import config

try:
    import cv2
    import numpy as np
    CV2_AVAILABLE = True
except ImportError:
    CV2_AVAILABLE = False


class StereoCalibrator:
    def __init__(self, calib_path: str = None, samples_dir: str = "calib_samples"):
        self.calib_path = calib_path or getattr(config, "CALIB_FILE", "stereo_calib.json")
        self.samples_dir = samples_dir
        os.makedirs(self.samples_dir, exist_ok=True)

        self.cols = getattr(config, "CHESSBOARD_COLS", 9)
        self.rows = getattr(config, "CHESSBOARD_ROWS", 6)
        self.square_mm = float(getattr(config, "CHESSBOARD_SQUARE_MM", 25.0))
        self.pattern_size = (self.cols, self.rows)

        self.obj_points = []
        self.img_points_l = []
        self.img_points_r = []
        self.image_size = None

        self._objp = None
        if CV2_AVAILABLE:
            self._objp = np.zeros((self.rows * self.cols, 3), np.float32)
            self._objp[:, :2] = np.mgrid[0:self.cols, 0:self.rows].T.reshape(-1, 2) * self.square_mm

    # очищает накопленные калибровочные пары кадров
    def reset(self):
        self.obj_points.clear()
        self.img_points_l.clear()
        self.img_points_r.clear()
        self.image_size = None

    # ищет углы шахматной доски на паре кадров и добавляет в выборку
    def add_stereo_pair(self, left_bgr, right_bgr, save_preview: bool = True) -> dict:
        if not CV2_AVAILABLE:
            return {"ok": False, "error": "opencv не установлен"}
        if left_bgr is None or right_bgr is None:
            return {"ok": False, "error": "пустой кадр с камеры"}

        gray_l = cv2.cvtColor(left_bgr, cv2.COLOR_BGR2GRAY)
        gray_r = cv2.cvtColor(right_bgr, cv2.COLOR_BGR2GRAY)
        self.image_size = (gray_l.shape[1], gray_l.shape[0])

        flags = cv2.CALIB_CB_ADAPTIVE_THRESH | cv2.CALIB_CB_NORMALIZE_IMAGE
        ok_l, corners_l = cv2.findChessboardCorners(gray_l, self.pattern_size, flags)
        ok_r, corners_r = cv2.findChessboardCorners(gray_r, self.pattern_size, flags)

        if not (ok_l and ok_r):
            return {
                "ok": False,
                "left_found": bool(ok_l),
                "right_found": bool(ok_r),
                "samples": len(self.obj_points),
                "msg": "шахматная доска не найдена на обоих кадрах одновременно",
            }

        criteria = (cv2.TERM_CRITERIA_EPS + cv2.TERM_CRITERIA_MAX_ITER, 30, 0.001)
        sub_l = cv2.cornerSubPix(gray_l, corners_l, (11, 11), (-1, -1), criteria)
        sub_r = cv2.cornerSubPix(gray_r, corners_r, (11, 11), (-1, -1), criteria)

        self.obj_points.append(self._objp.copy())
        self.img_points_l.append(sub_l)
        self.img_points_r.append(sub_r)
        count = len(self.obj_points)

        if save_preview:
            vis_l = cv2.drawChessboardCorners(left_bgr.copy(), self.pattern_size, sub_l, True)
            vis_r = cv2.drawChessboardCorners(right_bgr.copy(), self.pattern_size, sub_r, True)
            cv2.imwrite(os.path.join(self.samples_dir, f"pair_{count:02d}.jpg"), np.hstack((vis_l, vis_r)))

        return {
            "ok": True,
            "samples": count,
            "msg": f"захвачена пара #{count} (рекомендуется 10-15 пар под разными углами)",
        }

    # вычисляет матрицы камер, дисторсию, ректификацию и сохраняет в stereo_calib.json
    def compute_and_save(self) -> dict:
        if not CV2_AVAILABLE:
            return {"ok": False, "error": "opencv не установлен"}
        if len(self.obj_points) < 5 or self.image_size is None:
            return {
                "ok": False,
                "error": f"недостаточно кадров: {len(self.obj_points)} (нужно минимум 5)",
            }

        w, h = self.image_size
        ret_l, mtx_l, dist_l, _, _ = cv2.calibrateCamera(self.obj_points, self.img_points_l, (w, h), None, None)
        ret_r, mtx_r, dist_r, _, _ = cv2.calibrateCamera(self.obj_points, self.img_points_r, (w, h), None, None)

        stereo_flags = cv2.CALIB_FIX_INTRINSIC
        criteria = (cv2.TERM_CRITERIA_EPS + cv2.TERM_CRITERIA_MAX_ITER, 100, 1e-5)
        rms, mtx_l, dist_l, mtx_r, dist_r, R, T, E, F = cv2.stereoCalibrate(
            self.obj_points,
            self.img_points_l,
            self.img_points_r,
            mtx_l,
            dist_l,
            mtx_r,
            dist_r,
            (w, h),
            criteria=criteria,
            flags=stereo_flags,
        )

        R1, R2, P1, P2, Q, _, _ = cv2.stereoRectify(
            mtx_l, dist_l, mtx_r, dist_r, (w, h), R, T, alpha=0
        )

        baseline_mm = float(np.linalg.norm(T))
        focal_px = float(P1[0, 0])

        calib_data = {
            "timestamp": round(time.time(), 2),
            "image_size": [w, h],
            "rms_error": round(float(rms), 4),
            "baseline_mm": round(baseline_mm, 2),
            "focal_px": round(focal_px, 2),
            "mtx_l": mtx_l.tolist(),
            "dist_l": dist_l.tolist(),
            "mtx_r": mtx_r.tolist(),
            "dist_r": dist_r.tolist(),
            "R1": R1.tolist(),
            "R2": R2.tolist(),
            "P1": P1.tolist(),
            "P2": P2.tolist(),
            "Q": Q.tolist(),
        }

        with open(self.calib_path, "w", encoding="utf-8") as f:
            json.dump(calib_data, f, ensure_ascii=False, indent=2)

        return {
            "ok": True,
            "file": self.calib_path,
            "rms_error": calib_data["rms_error"],
            "baseline_mm": calib_data["baseline_mm"],
            "focal_px": calib_data["focal_px"],
        }


if __name__ == "__main__":
    # автономный консольный запуск калибровки с подключенной камеры
    if not CV2_AVAILABLE:
        print("ошибка: opencv не установлен")
        raise SystemExit(1)

    cap = cv2.VideoCapture(getattr(config, "CAM_LEFT_ID", 0))
    cap.set(cv2.CAP_PROP_FRAME_WIDTH, getattr(config, "CAM_WIDTH", 1280))
    cap.set(cv2.CAP_PROP_FRAME_HEIGHT, getattr(config, "CAM_HEIGHT", 480))
    cal = StereoCalibrator()

    print("калибратор стереопары: enter — снять кадр с доской, 'c' — рассчитать и сохранить, 'q' — выход")
    while True:
        cmd = input("[enter / c / q] >> ").strip().lower()
        if cmd == "q":
            break
        if cmd == "c":
            print(json.dumps(cal.compute_and_save(), ensure_ascii=False, indent=2))
            continue
        ok, frame = cap.read()
        if not ok or frame is None:
            print("ошибка чтения кадра")
            continue
        mid = frame.shape[1] // 2
        res = cal.add_stereo_pair(frame[:, :mid], frame[:, mid:])
        print(res)
    cap.release()
