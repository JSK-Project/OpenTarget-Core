# settings.py
from . import default_config as core
import subprocess


def _get_screen_size_fallback():
    return 1280, 720


def _get_screen_size_linux():
    try:
        out = subprocess.check_output(["xrandr", "--current"], text=True, stderr=subprocess.DEVNULL)
        for line in out.splitlines():
            if "*" in line:
                w, h = line.strip().split()[0].split("x")
                return int(w), int(h)
    except Exception:
        pass

    try:
        out = subprocess.check_output(["fbset", "-s"], text=True, stderr=subprocess.DEVNULL)
        for line in out.splitlines():
            line = line.strip()
            if line.startswith("geometry"):
                parts = line.split()
                return int(parts[1]), int(parts[2])
    except Exception:
        pass

    return _get_screen_size_fallback()
    
    



class Settings:
    def __init__(self):
        self.CAMERA_PROFILE = "color"

        # profile別の推奨（必要ならここで調整）
        self.LASER_THRESH = {
            "color": 220,       # RやVの閾値（例）
            "red_filter": 200,  # gray閾値（例）
            "ir": 200,          # gray閾値（例）
        }
        
        
        
        # ---- ゲーム選択 ----
        #self.GAME_ID = "trap"   # "trap" / "skeet" / "laser_target"
        self.GAME_ID = "skeet"   # "trap" / "skeet" / "laser_target"
        #self.GAME_ID = "laser_target"   # "trap" / "skeet" / "laser_target"
        #self.play_mode = 1

        # ---- サウンド ----
        self.SOUND_ENABLED = True

        # ---- 画面サイズ ----
        self.display_w, self.display_h = _get_screen_size_linux()
        self.center_x = self.display_w // 2
        self.center_y = self.display_h // 2


        # ---- 共通UI/キャリブ比率 ----
        self.max_radius = int(min(self.display_w, self.display_h) * core.MAX_RADIUS_RATIO)

        # ---- ArUco（キャリブで必須）----
        self.my_ids = core.MY_IDS
        self.marker_size = int(min(self.display_w, self.display_h) * core.MARKER_SIZE_RATIO)
        self.offset_x = int(self.display_w * core.OFFSET_RATIO)
        self.offset_y = int(self.display_h * core.OFFSET_RATIO)

        # ---- キャリブ保存 ----
        self.calib_save_path = core.CALIB_SAVE_PATH

        # ---- カメラ ----
        self.CAMERA_PROFILE = "red_filter"   # "color" / "red_filter"
        self.fps = 60
        self.exposure_game = 10000
        self.exposure_calib = 80000

        # 赤フィルター：ゲーム時のカメラ固定（CameraManager用）
        self.gain_game = 10.0
        self.contrast_game = 1.7
        self.sharpness_game = 1.0
        self.saturation_game = 0.0

        # ---- レーザー検出 ----
        self.DEBUG_LASER = False #False True

        # 面積フィルタ（環境依存）
        self.laser_size_min = 2
        self.laser_size_max = 500

        # LaserEngineの連射抑制（当面ここに置く）
        self.hit_cooldown = 0.5

        # 赤フィルター（最輝点方式）
        self.laser_rf_th_max = 90
        self.laser_rf_th_core_patch = 25
        self.laser_rf_sigma = 1.2
        self.laser_rf_patch_r = 25
        self.laser_rf_core_r = 2

        # ROI
        self.laser_roi_inset_px = 18
        self.laser_roi_erode_iter = 1
        self.laser_roi_erode_ksize = 7

        # HSV（フィルター無し用）
        self.laser_hsv_s_min = 120
        self.laser_hsv_v_min = 180

        # ---- （互換用）ゲーム系：いったん残すなら値だけ置く ----
        # ※本来は games/<id>/config.py に移す
        self.target_size = 10
        self.ring_count = 10
        self.max_hits = 10


        # ===== Laser timing =====
        # レーザー検出タイミング補正（秒）
        # カメラ遅延 / 無線遅延 / 解析遅延を補正
        self.laser_time_offset = -0.025
