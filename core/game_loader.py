# core/game_loader.py


import importlib
import inspect

from core.base_game import BaseGame


def load_game(game_id: str):
    module_path = f"games.{game_id}.game"

    try:
        mod = importlib.import_module(module_path)
    except ModuleNotFoundError as e:
        raise RuntimeError(f"ゲームモジュールが見つかりません: {module_path}") from e

    # 1) まず従来通り Game を優先
    game_class = getattr(mod, "Game", None)
    if game_class is not None:
        if not inspect.isclass(game_class):
            raise RuntimeError(f"{module_path} の Game はクラスではありません")
        if not issubclass(game_class, BaseGame):
            raise RuntimeError(f"{module_path} の Game は BaseGame を継承していません")
        return game_class

    # 2) Game が無ければ BaseGame 継承クラスを自動検出
    candidates = []

    for name, obj in inspect.getmembers(mod, inspect.isclass):
        # このモジュール内で定義されたクラスだけを見る
        if obj.__module__ != mod.__name__:
            continue

        # BaseGame 自身は除外
        if obj is BaseGame:
            continue

        if issubclass(obj, BaseGame):
            candidates.append(obj)

    if len(candidates) == 1:
        return candidates[0]

    if len(candidates) == 0:
        raise RuntimeError(
            f"{module_path} に BaseGame を継承したゲームクラスが見つかりません"
        )

    names = ", ".join(cls.__name__ for cls in candidates)
    raise RuntimeError(
        f"{module_path} に BaseGame 継承クラスが複数あります: {names}。"
        f" どれを使うか分かるように Game = <ClassName> を定義してください。"
    )
