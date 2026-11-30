"""Корень репозитория (родитель каталога backend/)."""
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]


def data_path(*parts: str) -> Path:
    return REPO_ROOT.joinpath("data", *parts)