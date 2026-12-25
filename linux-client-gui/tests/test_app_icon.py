from pathlib import Path

from PySide6.QtGui import QImage


def test_softether_gui_icon_asset_loads():
    icon_path = Path(__file__).parents[1] / "assets" / "softether-gui-icon.png"

    image = QImage(str(icon_path))

    assert not image.isNull()
    assert image.width() == image.height()
    assert image.hasAlphaChannel()
    assert image.pixelColor(0, 0).alpha() == 0
