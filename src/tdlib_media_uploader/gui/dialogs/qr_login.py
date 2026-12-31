"""Login links live only in the authorization dialog and TDLib worker."""

from PySide6.QtCore import Qt, Slot
from PySide6.QtGui import QImage, QPixmap
from PySide6.QtWidgets import QDialog, QDialogButtonBox, QLabel, QLineEdit, QVBoxLayout

from ...i18n import label as L


def render(link):
    import qrcode

    if not link.startswith("tg://login?token="):
        raise ValueError("Invalid QR login link")
    qr = qrcode.QRCode(box_size=5, border=4)
    qr.add_data(link)
    img = qr.make_image().convert("RGB")
    return QPixmap.fromImage(
        QImage(
            img.tobytes(),
            img.width,
            img.height,
            img.width * 3,
            QImage.Format.Format_RGB888,
        ).copy()
    )


class LoginChoice(QDialog):
    def __init__(self, parent, bridge, worker):
        super().__init__(parent)
        self.bridge = bridge
        self.worker = worker
        self.setWindowTitle(L("登录 Telegram", "Sign in to Telegram"))
        self.setWindowModality(Qt.WindowModality.WindowModal)
        form = QVBoxLayout(self)
        self.hint = QLabel()
        form.addWidget(self.hint)
        self.image = QLabel()
        self.image.setAlignment(Qt.AlignCenter)
        form.addWidget(self.image)
        self.phone = QLineEdit()
        self.phone.setPlaceholderText(
            L("国际区号和手机号", "Phone number with country code")
        )
        form.addWidget(self.phone)
        buttons = QDialogButtonBox(QDialogButtonBox.Cancel)
        self.use_qr = buttons.addButton(
            L("扫码登录", "Use QR code"), QDialogButtonBox.ActionRole
        )
        self.use_phone = buttons.addButton(
            L("手机号登录", "Use phone"), QDialogButtonBox.AcceptRole
        )
        self.use_phone.setDefault(True)
        self.use_phone.clicked.connect(lambda: self.answer(self.phone.text().strip()))
        self.use_qr.clicked.connect(lambda: self.answer("qr"))
        buttons.rejected.connect(self.reject)
        form.addWidget(buttons)
        bridge.supports_qr = True
        bridge.phone_requested.connect(self.choose, Qt.QueuedConnection)
        bridge.qr_changed.connect(self.show_link, Qt.QueuedConnection)
        worker.finished.connect(self.dispose)
        self.rejected.connect(worker.request_stop)

    def answer(self, value):
        if value:
            self.hide()
            self.bridge.answer(value)

    @Slot()
    def choose(self):
        if not self.worker.isRunning():
            return
        self.hint.setText(
            L("选择扫码或输入手机号", "Scan a code or enter your phone number")
        )
        for w in (self.phone, self.use_qr, self.use_phone):
            w.show()
        self.image.clear()
        self.show()

    @Slot(str)
    def show_link(self, link):
        self.image.clear()
        if not link or not self.worker.isRunning():
            self.hide()
            return
        for w in (self.phone, self.use_qr, self.use_phone):
            w.hide()
        try:
            self.image.setPixmap(render(link))
            self.hint.setText(
                L(
                    "用 Telegram 的「设置 → 设备」扫码，过期后自动刷新",
                    "Scan in Telegram Settings → Devices. Codes refresh automatically.",
                )
            )
        except (ValueError, ImportError):
            self.hint.setText(
                L(
                    "二维码不可用，请取消后使用手机号登录",
                    "QR unavailable. Cancel and sign in by phone.",
                )
            )
        self.show()

    @Slot()
    def dispose(self):
        self.image.clear()
        self.hide()
        self.deleteLater()
