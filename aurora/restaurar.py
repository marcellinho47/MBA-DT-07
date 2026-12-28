"""uv run python -m aurora.restaurar"""

from . import banco

if __name__ == "__main__":
    banco.restaurar()
    print("Reservas e visitantes restaurados ao estado de dados/. As conversas foram mantidas.")
