# main.py
#Version 0.9: For My Son
#March 11, 2026

import argparse
import os
import sys
import time
from pathlib import Path

import cv2
import numpy as np
import pygame
from picamera2 import Picamera2

from config.user_settings import Settings
from hardware.calibration import Calibration, CalibrationManager
from hardware.laser_platform import LaserEngine
from hardware.camera_manager import CameraManager
from core.sound_manager import SoundManager
from core.game_loader import load_game
from core.base_game import BaseGame


PROJECT_ROOT = Path(__file__).resolve().parent
ASSETS_DIR = PROJECT_ROOT / "assets"
SOUND_DIR = ASSETS_DIR / "sounds"
GAMES_DIR = PROJECT_ROOT / "games"


def _discover_games() -> list[str]:
    if not GAMES_DIR.exists():
        return []

    out: list[str] = []
    for p in sorted(GAMES_DIR.iterdir()):
        if p.is_dir() and (p / "game.py").is_file():
            out.append(p.name)
    return out


def _parse_args(argv: list[str]) -> argparse.Namespace:
    games = _discover_games()
    default_game = games[0] if games else None

    parser = argparse.ArgumentParser(
        prog="OpenTarget-Core",
        description="OpenTarget-Core launcher",
    )

    parser.add_argument(
        "--camera-profile",
        choices=["color", "red_filter", "ir"],
        default=None,
    )

    parser.add_argument(
        "--game",
        default=default_game,
    )

    parser.add_argument(
        "--list-games",
        action="store_true",
    )

    parser.add_argument(
        "--calibrate",
        action="store_true",
    )

    parser.add_argument(
        "--boot-wait",
        type=float,
        default=3.0,
    )

    parser.add_argument(
        "--windowed",
        action="store_true",
    )

    parser.add_argument(
        "--no-sound",
        action="store_true",
    )

    parser.add_argument(
        "--print-paths",
        action="store_true",
    )

    return parser.parse_args(argv)


def _load_common_sounds(sound: SoundManager):
    def p(name: str) -> Path:
        return SOUND_DIR / name

    def safe_load(key: str, filename: str, volume: float):
        path = p(filename)
        if not path.is_file():
            print(f"[WARN] sound file missing: {path}")
            return
        sound.load(key, str(path), volume=volume)

    safe_load("confirm", "confirm.wav", 0.7)
    safe_load("cancel", "cancel.wav", 0.7)


def _maybe_boot_recalibration_menu(sett: Settings, wait_sec: float) -> bool:
    if wait_sec <= 0:
        return False

    cv2.namedWindow("Boot Menu", cv2.WND_PROP_FULLSCREEN)
    cv2.setWindowProperty("Boot Menu", cv2.WND_PROP_FULLSCREEN, cv2.WINDOW_FULLSCREEN)

    start_wait = time.monotonic()
    print(f"Press [C] to recalibrate or wait {wait_sec:.1f} seconds...")

    do_calibration = False

    while time.monotonic() - start_wait < wait_sec:
        menu_img = np.zeros((sett.display_h, sett.display_w, 3), dtype=np.uint8)

        remaining = max(
            0,
            int(wait_sec - (time.monotonic() - start_wait))
        )

        cv2.putText(
            menu_img,
            f"Starting in {remaining}s...",
            (sett.center_x - 200, sett.center_y),
            cv2.FONT_HERSHEY_SIMPLEX,
            1.5,
            (255, 255, 255),
            2,
        )

        cv2.putText(
            menu_img,
            "Press [C] to Recalibrate",
            (sett.center_x - 250, sett.center_y + 100),
            cv2.FONT_HERSHEY_SIMPLEX,
            1.0,
            (0, 255, 255),
            2,
        )

        cv2.imshow("Boot Menu", menu_img)

        key = cv2.waitKey(1) & 0xFF
        if key == ord("c"):
            do_calibration = True
            break

    cv2.destroyWindow("Boot Menu")
    cv2.destroyAllWindows()

    return do_calibration


def _cleanup_pygame_cv():
    try:
        pygame.quit()
    except Exception:
        pass

    try:
        cv2.destroyAllWindows()
    except Exception:
        pass


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(sys.argv[1:] if argv is None else argv)

    if args.print_paths:
        print("CWD:", os.getcwd())
        print("PROJECT_ROOT:", PROJECT_ROOT)
        print("ASSETS_DIR:", ASSETS_DIR)
        print("SOUND_DIR:", SOUND_DIR)
        print("GAMES_DIR:", GAMES_DIR)

    if args.list_games:
        games = _discover_games()

        if not games:
            print("No games found under:", GAMES_DIR)
            return 1

        print("Available games:")
        for g in games:
            print(" -", g)

        return 0

    if not args.game:
        print("Error: --game is required")
        return 2

    game_path = GAMES_DIR / args.game / "game.py"
    if not game_path.is_file():
        print(f"Error: game not found: {args.game}")
        return 2

    sett = Settings()

    if args.camera_profile is not None:
        sett.CAMERA_PROFILE = args.camera_profile

    sett.WINDOWED = bool(args.windowed)

    pygame.init()

    picam2 = None
    cam_mgr = None
    sound = None

    try:
        if not args.no_sound:
            sound = SoundManager(sett)
            _load_common_sounds(sound)

        GameClass = load_game(args.game)

        if not issubclass(GameClass, BaseGame):
            raise RuntimeError(f"{args.game} must inherit from BaseGame")

        requires_calibration = getattr(GameClass, "REQUIRES_CALIBRATION", True)
        requires_laser_engine = getattr(GameClass, "REQUIRES_LASER_ENGINE", True)

        picam2 = Picamera2()
        matrix = None

        if requires_calibration:
            calib_mgr = CalibrationManager(sett)
            matrix = calib_mgr.load_matrix()

            do_calibration = args.calibrate or (matrix is None)

            if (not do_calibration) and (matrix is not None):
                do_calibration = _maybe_boot_recalibration_menu(
                    sett,
                    args.boot_wait
                )

            if do_calibration:
                try:
                    picam2.stop()
                except Exception:
                    pass

                calibrator = Calibration(sett, picam2)
                calibrator.start_camera_once()
                matrix = calibrator.camera_position_adjust()

                if matrix is None:
                    print("Calibration failed")
                    return 1

                calib_mgr.save_matrix(matrix)
                print("Calibration saved")

        else:
            print(f"[INFO] {args.game}: calibration not required")

        cam_mgr = CameraManager(picam2, sett)
        cam_mgr.start_game_camera()

        engine = None

        if requires_laser_engine:
            if matrix is None:
                raise RuntimeError("LaserEngine requires calibration matrix")
            engine = LaserEngine(sett, matrix)
        else:
            print(f"[INFO] {args.game}: LaserEngine not required")

        game = GameClass(sett, sound)
        game.start()
        game.run(picam2, engine)

        return 0

    except KeyboardInterrupt:
        return 0

    finally:
        if cam_mgr is not None:
            try:
                cam_mgr.stop()
            except Exception:
                pass

        if picam2 is not None:
            try:
                picam2.stop()
            except Exception:
                pass

        _cleanup_pygame_cv()


if __name__ == "__main__":
    raise SystemExit(main())
