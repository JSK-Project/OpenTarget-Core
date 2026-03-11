#core/base_game.py


from pathlib import Path
import pygame


class BaseGame:
    REQUIRES_CALIBRATION = True
    REQUIRES_LASER_ENGINE = True
    WINDOW_TITLE = "OpenTarget-Core"

    def __init__(self, settings, sound):
        self.s = settings
        self.sound = sound

        self.screen = None
        self.clock = None

        self.font_big = None
        self.font = None
        self.font_small = None
        self.sub = None

        self._create_screen()
        self._create_clock()
        self._create_fonts()

    def _create_screen(self):
        flags = 0 if getattr(self.s, "WINDOWED", False) else pygame.FULLSCREEN
        self.screen = pygame.display.set_mode((self.s.display_w, self.s.display_h), flags)
        pygame.display.set_caption(self.WINDOW_TITLE)

    def _create_clock(self):
        self.clock = pygame.time.Clock()

    def _create_fonts(self):
        self.font_big = pygame.font.SysFont("Arial", 120, bold=True)
        self.font = pygame.font.SysFont("Arial", 64, bold=True)
        self.font_small = pygame.font.SysFont("Arial", 28)
        self.sub = pygame.font.SysFont("Arial", 34)

    def _verify_initialized(self):
        required = ["screen", "clock", "font", "font_big", "font_small", "sub"]
        for name in required:
            if getattr(self, name, None) is None:
                raise RuntimeError(
                    f"{self.__class__.__name__} is not initialized correctly. "
                    f"Did you forget to call super().__init__(sett, sound)?"
                )

    def start(self):
        self._verify_initialized()

    def handle_common_events(self):
        for event in pygame.event.get():
            if event.type == pygame.QUIT:
                return False
            if event.type == pygame.KEYDOWN and event.key == pygame.K_ESCAPE:
                return False
        return True

    def clear_screen(self, color=(0, 0, 0)):
        self.screen.fill(color)

    # -------------------------
    # Asset paths
    # -------------------------
    def game_dir(self) -> Path:
        # 例: games.trap.game -> trap
        game_id = self.__class__.__module__.split(".")[1]
        return Path(__file__).resolve().parents[1] / "games" / game_id

    def game_assets_dir(self) -> Path:
        return self.game_dir() / "assets"

    def game_sounds_dir(self) -> Path:
        return self.game_assets_dir() / "sounds"

    def game_images_dir(self) -> Path:
        return self.game_assets_dir() / "images"

    # -------------------------
    # Sound helpers
    # -------------------------
    def load_sound(self, key: str, filename: str, volume: float = 1.0):
        if not self.sound:
            return

        path = self.game_sounds_dir() / filename
        if not path.is_file():
            print(f"[WARN] sound file missing: {path}")
            return

        self.sound.load(key, str(path), volume)

    def load_sounds(self, items):
        for key, filename, volume in items:
            self.load_sound(key, filename, volume)

    def play_sound(self, name: str):
        if self.sound:
            try:
                self.sound.play(name)
            except Exception:
                pass

    # -------------------------
    # Image helpers
    # -------------------------
    def load_image(self, filename: str, convert_alpha: bool = False):
        path = self.game_images_dir() / filename
        if not path.is_file():
            raise FileNotFoundError(f"Image not found: {path}")

        img = pygame.image.load(path)
        return img.convert_alpha() if convert_alpha else img.convert()

    def run(self, picam2, engine):
        raise NotImplementedError("Game must implement run()")
