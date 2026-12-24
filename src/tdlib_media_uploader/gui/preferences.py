"""Versioned desktop preferences stored alongside the application's data."""

from ..i18n import tr

from collections.abc import Mapping
import json
from pathlib import Path
from typing import Any

from ..config import paths
from ..core.identity import canonical_target, validate_send_target
from ..core.logging import write_app_log
from ..core.persistence import atomic_write_json


def target_label_key(target: Mapping[str, Any] | None) -> str:
    """Return a canonical lookup key for cached Telegram target display names."""
    if not isinstance(target, Mapping) or not target.get("chat_id"):
        return ""
    canonical = canonical_target(dict(target))
    if not canonical:
        return ""
    chat_id = canonical.get("chat_id", 0)
    if not chat_id:
        return ""
    return f"{canonical.get('target_mode', '')}:{chat_id}:{canonical.get('forum_topic_id', 0)}"


MAX_RECENT_TARGETS = 20


class UiPreferences:
    def __init__(self, path: Path | None = None):
        self.path = path if path is not None else paths.DATA_DIR / "ui_preferences.json"
        self.error = None
        self.theme_mode = "dark"
        self.language = "auto"
        self.close_to_tray = False
        self.target_labels: dict[str, dict[str, str]] = {}
        self.recent_targets: list[dict] = []
        self.pinned_groups: dict[int, str] = {}
        self.upload_profiles = {kind: {} for kind in ("video", "image", "mixed")}
        try:
            value = json.loads(self.path.read_text(encoding="utf-8"))
            if not isinstance(value, dict) or value.get("schema_version", 1) != 1:
                raise ValueError(tr("界面偏好文件版本或格式不受支持"))
            if value.get("language") in ("en", "zh_CN"):
                self.language = value["language"]
            self.close_to_tray = value.get("close_to_tray") is True
            mode = value.get("theme_mode")
            if mode in ("light", "dark"):
                self.theme_mode = mode
            profiles = value.get("upload_profiles")
            if isinstance(profiles, dict):
                for kind in self.upload_profiles:
                    entries = profiles.get(kind)
                    if isinstance(entries, dict):
                        self.upload_profiles[kind] = {
                            name: fields for name, fields in entries.items()
                            if name.strip() and isinstance(fields, dict) and fields
                        }
            labels = value.get("target_labels")
            if isinstance(labels, dict):
                for key, entry in labels.items():
                    if isinstance(key, str) and isinstance(entry, dict):
                        self.target_labels[key] = {
                            "chat_title": str(entry.get("chat_title", "") or ""),
                            "topic_name": str(entry.get("topic_name", "") or ""),
                        }
            recent = value.get("recent_targets")
            if isinstance(recent, list):
                seen = set()
                for target in recent:
                    try:
                        target = validate_send_target(target)
                    except ValueError:
                        continue
                    key = target_label_key(target)
                    if key not in seen:
                        seen.add(key)
                        self.recent_targets.append(target)
                    if len(self.recent_targets) == MAX_RECENT_TARGETS:
                        break
            pinned = value.get("pinned_groups")
            if isinstance(pinned, dict):
                for raw_id, title in pinned.items():
                    try:
                        chat_id = int(raw_id)
                    except ValueError:
                        continue
                    if chat_id < 0 and isinstance(title, str):
                        self.pinned_groups[chat_id] = title.strip() or str(chat_id)
        except FileNotFoundError:
            pass
        except (OSError, ValueError) as exc:
            self.error = tr('无法读取界面偏好（{0}）：{1}').format(self.path, exc)

    def _payload(self) -> dict[str, Any]:
        payload: dict[str, Any] = {"schema_version": 1, "theme_mode": self.theme_mode}
        if self.language != "auto":
            payload["language"] = self.language
        if self.close_to_tray:
            payload["close_to_tray"] = True
        if self.target_labels:
            payload["target_labels"] = dict(self.target_labels)
        if self.recent_targets:
            payload["recent_targets"] = self.recent_targets
        if self.pinned_groups:
            payload["pinned_groups"] = self.pinned_groups
        if any(self.upload_profiles.values()):
            payload["upload_profiles"] = self.upload_profiles
        return payload

    def set_upload_profile(self, kind: str, name: str, fields: dict | None):
        if self.error:
            raise ValueError(self.error)
        name = name.strip()
        if not name or kind not in self.upload_profiles:
            raise ValueError(tr("请填写有效的上传方案名称。"))
        previous = self.upload_profiles[kind]
        updated = previous.copy()
        if fields is None:
            updated.pop(name, None)
        else:
            updated[name] = dict(fields)
        self.upload_profiles[kind] = updated
        try:
            atomic_write_json(self.path, self._payload())
        except Exception:
            self.upload_profiles[kind] = previous
            raise

    def save_language(self, language: str):
        if language not in ("auto", "en", "zh_CN"):
            raise ValueError(language)
        if self.error:
            raise ValueError(self.error)
        payload = self._payload()
        payload.pop("language", None)
        if language != "auto":
            payload["language"] = language
        atomic_write_json(self.path, payload)
        self.language = language

    def save_close_to_tray(self, enabled):
        if self.error:
            raise ValueError(self.error)
        previous = self.close_to_tray
        self.close_to_tray = enabled
        try:
            atomic_write_json(self.path, self._payload())
        except Exception:
            self.close_to_tray = previous
            raise

    def save_theme(self, mode):
        if self.error:
            raise ValueError(self.error)
        if mode not in ("dark", "light"):
            raise ValueError(tr("无效的主题模式"))
        previous = self.theme_mode
        self.theme_mode = mode
        try:
            atomic_write_json(self.path, self._payload())
        except Exception:
            self.theme_mode = previous
            raise

    def get_target_label(self, target: Mapping[str, Any] | None) -> dict[str, str]:
        key = target_label_key(target)
        return dict(self.target_labels.get(key, {})) if key else {}

    def save_target_label(
        self,
        target: Mapping[str, Any] | None,
        *,
        chat_title: str = "",
        topic_name: str = "",
    ) -> bool:
        if self.error:
            return False
        key = target_label_key(target)
        if not key:
            return False
        cleaned_chat = str(chat_title or "").strip()
        cleaned_topic = str(topic_name or "").strip()
        if not cleaned_chat and not cleaned_topic:
            return False
        entry = {
            "chat_title": cleaned_chat or self.target_labels.get(key, {}).get("chat_title", ""),
            "topic_name": cleaned_topic or self.target_labels.get(key, {}).get("topic_name", ""),
        }
        if self.target_labels.get(key) == entry:
            return False
        had_previous = key in self.target_labels
        previous = dict(self.target_labels[key]) if had_previous else None
        self.target_labels[key] = entry
        try:
            atomic_write_json(self.path, self._payload())
        except Exception as exc:
            if had_previous and previous is not None:
                self.target_labels[key] = previous
            else:
                self.target_labels.pop(key, None)
            write_app_log(
                "WARNING",
                tr('保存 Telegram 目标名称缓存失败（{0}）：{1}').format(self.path, exc),
                source="gui/preferences",
            )
            return False
        return True

    def remember_target(self, target):
        if self.error:
            return
        target = validate_send_target(dict(target))
        previous = self.recent_targets
        updated = [target, *(entry for entry in previous if entry != target)][:MAX_RECENT_TARGETS]
        if updated == previous:
            return
        self.recent_targets = updated
        try:
            atomic_write_json(self.path, self._payload())
        except (OSError, RuntimeError) as error:
            self.recent_targets = previous
            write_app_log("WARNING", tr('保存最近 Telegram 目标失败：{0}').format(error), source="gui/preferences")

    def set_group_pinned(self, chat_id: int, title: str, *, pinned: bool) -> None:
        if self.error:
            raise ValueError(self.error)
        if chat_id >= 0:
            raise ValueError(tr("群组 Chat ID 必须为负整数"))
        previous = self.pinned_groups
        updated = previous.copy()
        if pinned:
            updated[chat_id] = title.strip() or str(chat_id)
        else:
            updated.pop(chat_id, None)
        if updated == previous:
            return
        self.pinned_groups = updated
        try:
            atomic_write_json(self.path, self._payload())
        except Exception:
            self.pinned_groups = previous
            raise

    def format_target_summary(self, target: Mapping[str, Any] | None) -> str:
        """Format a compact target string preferring cached names with numeric fallback."""
        if not isinstance(target, Mapping):
            return tr("未配置")
        chat_id = target.get("chat_id")
        topic_id = target.get("forum_topic_id")
        mode = str(target.get("target_mode", "forum_topic") or "forum_topic")
        labels = self.get_target_label(target)
        chat_text = labels.get("chat_title") or (str(chat_id) if chat_id else tr("未配置"))
        if mode == "channel":
            return tr('{0}（频道）').format(chat_text) if labels.get("chat_title") else str(chat_id or tr("未配置"))
        topic_text = labels.get("topic_name") or (str(topic_id) if topic_id else "")
        return f"{chat_text} / {topic_text}" if topic_text else chat_text
