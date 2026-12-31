# -*- coding: utf-8 -*-
"""Local QR code dialog for Telegram cross-device login."""

from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QImage, QPixmap
from PySide6.QtWidgets import (
    QDialog,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QVBoxLayout,
)

from ..theme import SPACE


def render_qr_pixmap(link: str, box: int = 260) -> QPixmap | None:
    """Render a login link as a QR image entirely offline."""

    try:
        import qrcode
    except ImportError:
        return None
    try:
        qr = qrcode.QRCode(
            version=None,
            error_correction=qrcode.constants.ERROR_CORRECT_M,
            box_size=8,
            border=2,
        )
        qr.add_data(str(link))
        qr.make(fit=True)
        image = qr.make_image(fill_color="black", back_color="white").convert("RGB")
        data = image.tobytes("raw", "RGB")
        qimage = QImage(data, image.width, image.height, QImage.Format.Format_RGB888)
        pixmap = QPixmap.fromImage(qimage)
        return pixmap.scaled(box, box, Qt.AspectRatioMode.KeepAspectRatio,
                             Qt.TransformationMode.SmoothTransformation)
    except Exception:
        return None


class QrLoginDialog(QDialog):
    """Display the TDLib login link as a scannable QR code with fallback actions."""

    refresh_requested = Signal()
    phone_login_requested = Signal()
    cancelled = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Telegram 扫码登录")
        self.setModal(False)
        self.setMinimumWidth(380)
        self._link = ""

        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 18, 20, 18)
        layout.setSpacing(SPACE["sm"])

        title = QLabel("请使用已登录 Telegram 的设备扫码确认")
        title.setObjectName("sectionTitle")
        title.setWordWrap(True)
        layout.addWidget(title)

        self.qr_label = QLabel()
        self.qr_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.qr_label.setMinimumSize(260, 260)
        self.qr_label.setObjectName("surfaceCard")
        self.qr_label.setStyleSheet("background: #FFFFFF; border-radius: 12px; padding: 8px;")
        layout.addWidget(self.qr_label, 0, Qt.AlignmentFlag.AlignCenter)

        self.status_label = QLabel("正在等待 Telegram 生成二维码…")
        self.status_label.setObjectName("mutedLabel")
        self.status_label.setWordWrap(True)
        layout.addWidget(self.status_label)

        link_row = QHBoxLayout()
        link_row.setSpacing(6)
        self.link_edit = QLineEdit()
        self.link_edit.setReadOnly(True)
        self.link_edit.setPlaceholderText("登录链接将显示在这里")
        self.link_edit.setAccessibleName("扫码登录链接")
        copy_btn = QPushButton("复制链接")
        copy_btn.setObjectName("secondaryButton")
        copy_btn.clicked.connect(self._copy_link)
        link_row.addWidget(self.link_edit, 1)
        link_row.addWidget(copy_btn)
        layout.addLayout(link_row)

        actions = QHBoxLayout()
        actions.setSpacing(8)
        refresh_btn = QPushButton("刷新二维码")
        refresh_btn.setObjectName("secondaryButton")
        refresh_btn.clicked.connect(self.refresh_requested.emit)
        phone_btn = QPushButton("改用手机号登录")
        phone_btn.setObjectName("secondaryButton")
        phone_btn.clicked.connect(self.phone_login_requested.emit)
        cancel_btn = QPushButton("取消")
        cancel_btn.clicked.connect(self._on_cancel)
        actions.addWidget(refresh_btn)
        actions.addWidget(phone_btn)
        actions.addStretch(1)
        actions.addWidget(cancel_btn)
        layout.addLayout(actions)

    def set_link(self, link: str):
        self._link = str(link or "")
        self.link_edit.setText(self._link)
        pixmap = render_qr_pixmap(self._link)
        if pixmap is not None:
            self.qr_label.setPixmap(pixmap)
            self.status_label.setText("请用 Telegram 扫一扫；二维码约 1–2 分钟有效，过期会自动刷新。")
        else:
            self.qr_label.setText("无法生成二维码图片，请复制上方链接在已登录 Telegram 的设备打开。")
            self.status_label.setText("二维码渲染组件不可用，可直接复制登录链接完成确认。")

    def set_status(self, text: str):
        self.status_label.setText(str(text))

    def _copy_link(self):
        if self._link:
            self.link_edit.selectAll()
            self.link_edit.copy()

    def _on_cancel(self):
        self.cancelled.emit()
        self.hide()


__all__ = ["QrLoginDialog", "render_qr_pixmap"]
