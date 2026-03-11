# calibration.py

from picamera2 import Picamera2
import cv2
import numpy as np
import time
import pickle
import os


class Calibration:
    def __init__(self, settings, camera):
        self.s = settings
        self.picam2 = camera

        # =========================
        # ArUco
        # =========================
        self.ARUCO_DICT = cv2.aruco.getPredefinedDictionary(cv2.aruco.DICT_ARUCO_ORIGINAL)
        self.matrix = None
        self.inv_matrix = None

        # =========================
        # Focus
        # =========================
        # "af"     : AF対応。ArUco安定時の LensPosition を保存
        # "manual" : LensPosition を手動調整して保存
        # "none"   : プログラムでフォーカス制御不可
        self.focus_mode = "none"
        self.focus_value = None

    def get_frame(self):
        frame = self.picam2.capture_array()
        return cv2.flip(frame, -1)

    # =========================================================
    # カメラ起動（キャリブレーション用）
    # =========================================================
    def start_camera_once(self):
        try:
            self.picam2.stop()
        except Exception:
            pass

        config = self.picam2.create_video_configuration(
            main={"size": (640, 480), "format": "RGB888"}
        )

        self.picam2.configure(config)
        self.picam2.start()

        self.picam2.set_controls({
            "AeEnable": False,
            "ExposureTime": self.s.exposure_calib,
            "AnalogueGain": 1.0
        })

        print(f"=== Calibration Mode: Exposure {self.s.exposure_calib} ===")

        # オートフォーカス対応なら有効化
        self.focus_mode = "none"
        self.focus_value = None

        try:
            self.picam2.set_controls({"AfMode": 2})
            self.focus_mode = "af"
            print("=== Calibration Focus: AF ===")
        except Exception:
            # AFがダメなら LensPosition 手動が使えるか試す
            try:
                test_focus = float(getattr(self.s, "calib_focus_value", 1.0))
                self.picam2.set_controls({"LensPosition": test_focus})
                self.focus_mode = "manual"
                self.focus_value = test_focus
                print("=== Calibration Focus: MANUAL LensPosition ===")
            except Exception:
                self.focus_mode = "none"
                self.focus_value = None
                print("=== Calibration Focus: NONE ===")

    def _read_lens_position(self):
        try:
            meta = self.picam2.capture_metadata()
        except Exception:
            return None

        if not isinstance(meta, dict):
            return None

        value = meta.get("LensPosition", None)
        if value is None:
            return None

        try:
            return float(value)
        except Exception:
            return None

    def _apply_exposure_gain(self, exposure_us, gain):
        try:
            self.picam2.set_controls({
                "AeEnable": False,
                "ExposureTime": int(exposure_us),
                "AnalogueGain": float(gain)
            })
        except Exception:
            try:
                self.picam2.set_controls({
                    "ExposureTime": int(exposure_us),
                    "AnalogueGain": float(gain)
                })
            except Exception:
                pass

    def _apply_manual_focus(self, focus_value):
        try:
            self.picam2.set_controls({"LensPosition": float(focus_value)})
            return True
        except Exception:
            return False

    # =========================================================
    # カメラ位置調整
    # =========================================================
    def camera_position_adjust(self):
        screen = np.ones(
            (self.s.display_h, self.s.display_w, 3),
            dtype=np.uint8
        ) * 255

        pos = [
            (self.s.center_x - self.s.offset_x, self.s.center_y - self.s.offset_y),
            (self.s.center_x + self.s.offset_x - self.s.marker_size, self.s.center_y - self.s.offset_y),
            (self.s.center_x + self.s.offset_x - self.s.marker_size, self.s.center_y + self.s.offset_y - self.s.marker_size),
            (self.s.center_x - self.s.offset_x, self.s.center_y + self.s.offset_y - self.s.marker_size),
        ]

        for i, p in enumerate(pos):
            marker = cv2.aruco.generateImageMarker(
                self.ARUCO_DICT,
                self.s.my_ids[i],
                self.s.marker_size
            )
            screen[p[1]:p[1] + self.s.marker_size, p[0]:p[0] + self.s.marker_size] = \
                cv2.cvtColor(marker, cv2.COLOR_GRAY2BGR)

        cv2.namedWindow("Camera Adjust", cv2.WND_PROP_FULLSCREEN)
        cv2.setWindowProperty("Camera Adjust", cv2.WND_PROP_FULLSCREEN, cv2.WINDOW_FULLSCREEN)

        detector = cv2.aruco.ArucoDetector(self.ARUCO_DICT, cv2.aruco.DetectorParameters())
        found_start_time = None
        REQUIRED_STABLE_TIME = 3.0

        exposure_us = int(self.s.exposure_calib)
        gain = 1.0 if getattr(self.s, "calib_gain", None) is None else float(self.s.calib_gain)

        if self.focus_mode == "manual":
            focus_value = 1.0 if self.focus_value is None else float(self.focus_value)
        else:
            focus_value = None

        self._apply_exposure_gain(exposure_us, gain)

        while True:
            display_main = screen.copy()
            frame = self.get_frame()

            pw, ph = 320, 240
            px = self.s.center_x - pw // 2
            py = self.s.center_y - ph // 2

            preview_small = cv2.flip(frame, 0)
            preview_small = cv2.resize(preview_small, (pw, ph))
            display_main[py:py + ph, px:px + pw] = preview_small

            gray = cv2.cvtColor(frame, cv2.COLOR_RGB2GRAY)
            corners, ids, _ = detector.detectMarkers(gray)

            is_all_found = False
            if ids is not None and len(ids) >= 4:
                found_ids = ids.flatten()
                if all(mid in found_ids for mid in self.s.my_ids):
                    is_all_found = True

            # -------------------------
            # UI表示（画像の下に固定）
            # -------------------------
            info_x = px
            info_y = py + ph + 30
            line_h = 30

            cv2.putText(display_main, "W/S: Exposure  A/D: Gain",
                        (info_x, info_y),
                        cv2.FONT_HERSHEY_SIMPLEX, 0.8, (50, 50, 50), 2)

            cv2.putText(display_main, f"Exposure: {exposure_us}",
                        (info_x, info_y + line_h),
                        cv2.FONT_HERSHEY_SIMPLEX, 0.8, (50, 50, 50), 2)

            cv2.putText(display_main, f"Gain: {gain:.1f}",
                        (info_x, info_y + line_h * 2),
                        cv2.FONT_HERSHEY_SIMPLEX, 0.8, (50, 50, 50), 2)

            status_y = info_y + line_h * 4

            if self.focus_mode == "manual":
                cv2.putText(display_main, f"Z/X: Focus  Focus: {focus_value:.2f}",
                            (info_x, info_y + line_h * 3),
                            cv2.FONT_HERSHEY_SIMPLEX, 0.8, (50, 50, 50), 2)

            elif self.focus_mode == "af":
                lens_now = self._read_lens_position()
                if lens_now is not None:
                    self.focus_value = lens_now
                if self.focus_value is not None:
                    cv2.putText(display_main, f"AF Lens: {self.focus_value:.2f}",
                                (info_x, info_y + line_h * 3),
                                cv2.FONT_HERSHEY_SIMPLEX, 0.8, (50, 50, 50), 2)

            if is_all_found:
                if found_start_time is None:
                    found_start_time = time.time()

                elapsed = time.time() - found_start_time
                remaining = max(0, REQUIRED_STABLE_TIME - elapsed)

                text = f"OK {remaining:.1f}s" if remaining > 0 else "CALIBRATING"
                cv2.putText(display_main, text, (info_x, status_y),
                            cv2.FONT_HERSHEY_SIMPLEX, 1.0, (0, 150, 0), 2)

                if elapsed >= REQUIRED_STABLE_TIME:
                    if self.focus_mode == "af":
                        lens_now = self._read_lens_position()
                        if lens_now is not None:
                            self.focus_value = lens_now

                    self.perform_calibration_math(frame, corners, ids, pos)

                    self.s.exposure_calib = int(exposure_us)
                    self.s.calib_gain = float(gain)
                    self.s.calib_focus_mode = self.focus_mode
                    self.s.calib_focus_value = self.focus_value

                    if self.focus_mode == "af" and self.focus_value is not None:
                        try:
                            self.picam2.set_controls({
                                "AfMode": 0,
                                "LensPosition": float(self.focus_value)
                            })
                        except Exception:
                            pass

                    break
            else:
                found_start_time = None
                cv2.putText(display_main, "Searching", (info_x, status_y),
                            cv2.FONT_HERSHEY_SIMPLEX, 1.0, (0, 0, 255), 2)

            cv2.imshow("Camera Adjust", display_main)

            key = cv2.waitKeyEx(1)

            if key == ord("q"):
                cv2.destroyWindow("Camera Adjust")
                cv2.destroyAllWindows()
                return None

            elif key in (ord("w"), ord("W")):
                exposure_us = min(200000, exposure_us + 1000)
                self._apply_exposure_gain(exposure_us, gain)

            elif key in (ord("s"), ord("S")):
                exposure_us = max(100, exposure_us - 1000)
                self._apply_exposure_gain(exposure_us, gain)

            elif key in (ord("d"), ord("D")):
                gain = min(32.0, gain + 0.1)
                self._apply_exposure_gain(exposure_us, gain)

            elif key in (ord("a"), ord("A")):
                gain = max(1.0, gain - 0.1)
                self._apply_exposure_gain(exposure_us, gain)

            elif key in (ord("z"), ord("Z")) and self.focus_mode == "manual":
                focus_value = max(0.0, focus_value - 0.1)
                if self._apply_manual_focus(focus_value):
                    self.focus_value = focus_value

            elif key in (ord("x"), ord("X")) and self.focus_mode == "manual":
                focus_value = min(32.0, focus_value + 0.1)
                if self._apply_manual_focus(focus_value):
                    self.focus_value = focus_value

        cv2.destroyWindow("Camera Adjust")
        cv2.destroyAllWindows()
        return self.matrix
    # =========================================================
    # キャリブレーション計算
    # =========================================================
    def perform_calibration_math(self, frame, corners, ids, pos):
        dst_coords = []
        for p in pos:
            dst_coords.append([
                p[0] + self.s.marker_size / 2,
                p[1] + self.s.marker_size / 2
            ])

        pts_map = {int(mid): np.mean(c[0], axis=0) for mid, c in zip(ids, corners)}

        src = np.array([
            pts_map[self.s.my_ids[0]],
            pts_map[self.s.my_ids[1]],
            pts_map[self.s.my_ids[2]],
            pts_map[self.s.my_ids[3]]
        ], dtype="float32")

        dst = np.array(dst_coords, dtype="float32")

        self.matrix, _ = cv2.findHomography(src, dst)
        self.inv_matrix, _ = cv2.findHomography(dst, src)

        print("=== Calibration Success ===")
        return self.matrix


class CalibrationManager:
    def __init__(self, settings):
        self.s = settings
        self.matrix = None
        self.save_path = self.s.calib_save_path

    def save_matrix(self, matrix):
        """行列をファイルに保存する"""
        try:
            data = {
                "matrix": matrix,
                "focus_mode": getattr(self.s, "calib_focus_mode", "none"),
                "focus_value": getattr(self.s, "calib_focus_value", None),
            }
            with open(self.save_path, 'wb') as f:
                pickle.dump(data, f)
            print(f"Calibration saved to {self.save_path}")
            self.matrix = matrix
        except Exception as e:
            print(f"Failed to save calibration: {e}")

    def load_matrix(self):
        """ファイルから行列を読み込む。失敗したらNoneを返す"""
        if os.path.exists(self.save_path):
            try:
                with open(self.save_path, 'rb') as f:
                    data = pickle.load(f)

                # 旧形式互換: 直接 matrix が入っている場合
                if isinstance(data, dict) and "matrix" in data:
                    self.matrix = data["matrix"]
                    self.s.calib_focus_mode = data.get("focus_mode", "none")
                    self.s.calib_focus_value = data.get("focus_value", None)

                    if data.get("exposure_calib", None) is not None:
                        self.s.exposure_calib = data["exposure_calib"]
                    if data.get("calib_gain", None) is not None:
                        self.s.calib_gain = data["calib_gain"]
                else:
                    self.matrix = data

                print("Calibration loaded successfully.")
                return self.matrix
            except Exception as e:
                print(f"Failed to load calibration: {e}")
        return None

    def calculate_matrix(self, camera_pts, screen_pts):
        """
        4点の対応座標からホモグラフィ行列を計算する
        camera_pts: カメラで見つけた4点の(x, y)
        screen_pts: ディスプレイに表示した4点の(x, y)
        """
        c_pts = np.array(camera_pts, dtype=np.float32)
        s_pts = np.array(screen_pts, dtype=np.float32)

        matrix, _ = cv2.findHomography(c_pts, s_pts)
        return matrix
