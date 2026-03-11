# hardware/camera_manager.py


import json
import pickle
from pathlib import Path


class CameraManager:
    def __init__(self, picam2, settings):
        self.picam2 = picam2
        self.s = settings

        self.project_root = Path(__file__).resolve().parents[1]
        self.exposure_override_path = self.project_root / "config" / "exposure_override.json"
        self.calib_save_path = Path(self.s.calib_save_path)

    # =========================================================
    # Public
    # =========================================================
    def start_game_camera(self):
        """
        本番ゲーム用カメラ起動
        - 露出/ゲイン: exposure_override.json を使う
        - フォーカス: calibration保存値を使う
        """
        try:
            self.picam2.stop()
        except Exception:
            pass

        config = self.picam2.create_video_configuration(
            main={"size": (640, 480), "format": "RGB888"}
        )
        self.picam2.configure(config)
        self.picam2.start()

        # 本番用 露出・ゲイン
        exposure_time, analogue_gain = self._load_game_exposure_gain()
        self._apply_exposure_gain(exposure_time, analogue_gain)

        # キャリブ保存済みフォーカス
        self._apply_saved_focus()

    def stop(self):
        try:
            self.picam2.stop()
        except Exception:
            pass

    # =========================================================
    # Exposure / Gain
    # =========================================================
    def _load_game_exposure_gain(self):
        """
        本番で使う露出・ゲイン
        優先順位:
        1. config/exposure_override.json
        2. settings のデフォルト値
        """
        default_exposure = int(getattr(self.s, "exposure_game", 10000))
        default_gain = float(getattr(self.s, "game_gain", 1.0))

        if not self.exposure_override_path.is_file():
            return default_exposure, default_gain

        try:
            data = json.loads(self.exposure_override_path.read_text(encoding="utf-8"))
            exposure = int(data.get("ExposureTime", default_exposure))
            gain = float(data.get("AnalogueGain", default_gain))
            return exposure, gain
        except Exception as e:
            print(f"[WARN] failed to load exposure override: {e}")
            return default_exposure, default_gain

    def _apply_exposure_gain(self, exposure_time, analogue_gain):
        controls = {
            "AeEnable": False,
            "ExposureTime": int(exposure_time),
            "AnalogueGain": float(analogue_gain),
        }

        try:
            self.picam2.set_controls(controls)
        except Exception:
            controls.pop("AeEnable", None)
            try:
                self.picam2.set_controls(controls)
            except Exception as e:
                print(f"[WARN] failed to apply exposure/gain controls: {e}")

    # =========================================================
    # Focus
    # =========================================================
    def _apply_saved_focus(self):
        """
        calibration保存ファイルから focus_mode / focus_value を読んで再適用する。
        注意:
        - ArUcoキャリブ時の exposure/gain は使わない
        - focus だけ使う
        """
        focus_mode, focus_value = self._load_saved_focus()

        if focus_mode is None:
            return

        if focus_mode == "af" and focus_value is not None:
            try:
                self.picam2.set_controls({
                    "AfMode": 0,
                    "LensPosition": float(focus_value)
                })
                print(f"[INFO] focus locked from calibration: AF -> LensPosition={focus_value:.2f}")
            except Exception as e:
                print(f"[WARN] failed to apply AF locked focus: {e}")
            return

        if focus_mode == "manual" and focus_value is not None:
            try:
                self.picam2.set_controls({
                    "LensPosition": float(focus_value)
                })
                print(f"[INFO] focus restored from calibration: manual -> LensPosition={focus_value:.2f}")
            except Exception as e:
                print(f"[WARN] failed to apply manual focus: {e}")
            return

        # focus_mode == "none" は何もしない

    def _load_saved_focus(self):
        """
        calibration保存ファイルから focus だけ読む
        戻り値:
            (focus_mode, focus_value)
        """
        if not self.calib_save_path.is_file():
            return None, None

        try:
            with open(self.calib_save_path, "rb") as f:
                data = pickle.load(f)
        except Exception as e:
            print(f"[WARN] failed to load calibration focus data: {e}")
            return None, None

        # 新形式: dict
        if isinstance(data, dict):
            focus_mode = data.get("focus_mode", None)
            focus_value = data.get("focus_value", None)
            return focus_mode, focus_value

        # 旧形式: matrixだけ
        return None, None
