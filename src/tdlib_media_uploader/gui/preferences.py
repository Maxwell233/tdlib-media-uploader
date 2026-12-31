"""Versioned desktop preferences stored alongside the application's data."""

from collections.abc import Callable, Mapping
import json
from pathlib import Path
from typing import Any

from ..config import paths
from ..core.identity import canonical_target, validate_source_target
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
        self.target_labels: dict[str, dict[str, str]] = {}
        self.recent_targets: list[dict] = []
        self.pinned_groups: dict[int, str] = {}
        self.upload_profiles = {kind: {} for kind in ("video", "image", "mixed")}
        # Formatting rules remembered per workbench page ("toc", "title").
        self.page_options: dict[str, dict[str, Any]] = {"toc": {}, "title": {}}
        # Saved configuration profiles for the directory/title workbenches.
        self.page_profiles: dict[str, dict[str, dict[str, Any]]] = {"toc": {}, "title": {}}
        # History scan scope per workbench ("all" / "time" / "count" + unit).
        self.page_scan_scopes: dict[str, dict[str, Any]] = {"toc": {}, "title": {}}
        # Last selected source for the merged Message Manager (shared by both pages).
        self.shared_message_source: dict[str, Any] = {}
        # Image/video/mixed upload pages may share one local source directory.
        self.shared_source_dir = False
        self.shared_source_path = ""
        # Tray / floating upload monitor options.
        self.shell_options: dict[str, Any] = {}
        # Media download page options ("directory", "by_album", "skip_existing", "types").
        self.download_options: dict[str, Any] = {}
        # Message forward page options ("mode", "remove_caption", "target").
        self.forward_options: dict[str, Any] = {}
        # Unconfirmed upload page options ("auto_resend": bool).
        self.inflight_options: dict[str, Any] = {}
        # Last updated directory message IDs per Telegram target.
        self.toc_update_ids: dict[str, str] = {}
        try:
            value = json.loads(self.path.read_text(encoding="utf-8"))
            if not isinstance(value, dict) or value.get("schema_version", 1) != 1:
                raise ValueError("界面偏好文件版本或格式不受支持")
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
                        target = validate_source_target(target)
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
            pages = value.get("page_options")
            if isinstance(pages, dict):
                for name in self.page_options:
                    entry = pages.get(name)
                    if isinstance(entry, dict):
                        self.page_options[name] = {
                            str(key): item for key, item in entry.items()
                            if isinstance(key, str) and isinstance(item, (bool, int, float, str))
                        }
            profiles = value.get("page_profiles")
            if isinstance(profiles, dict):
                for name in self.page_profiles:
                    entries = profiles.get(name)
                    if isinstance(entries, dict):
                        self.page_profiles[name] = {
                            str(key): {
                                str(k): v for k, v in fields.items()
                                if isinstance(k, str) and isinstance(v, (bool, int, float, str))
                            }
                            for key, fields in entries.items()
                            if str(key).strip() and isinstance(fields, dict) and fields
                        }
            scopes = value.get("page_scan_scopes")
            if isinstance(scopes, dict):
                for name in self.page_scan_scopes:
                    entry = scopes.get(name)
                    if isinstance(entry, dict):
                        self.page_scan_scopes[name] = {
                            str(key): item for key, item in entry.items()
                            if isinstance(key, str) and isinstance(item, (bool, int, float, str))
                        }
            shared_source = value.get("shared_message_source")
            if isinstance(shared_source, dict) and shared_source.get("chat_id"):
                self.shared_message_source = dict(shared_source)
            self.shared_source_dir = bool(value.get("shared_source_dir", False))
            shared_path = value.get("shared_source_path", "")
            self.shared_source_path = str(shared_path) if isinstance(shared_path, str) else ""
            shell = value.get("shell_options")
            if isinstance(shell, dict):
                self.shell_options = {
                    str(key): item for key, item in shell.items()
                    if isinstance(key, str) and isinstance(item, (bool, int, float, str))
                }
            downloads = value.get("download_options")
            if isinstance(downloads, dict):
                self.download_options = {
                    str(key): item for key, item in downloads.items()
                    if isinstance(key, str) and isinstance(item, (bool, int, float, str))
                }
            forwards = value.get("forward_options")
            if isinstance(forwards, dict):
                self.forward_options = {
                    str(key): item for key, item in forwards.items()
                    if isinstance(key, str) and isinstance(item, (bool, int, float, str))
                }
            inflight = value.get("inflight_options")
            if isinstance(inflight, dict):
                self.inflight_options = {
                    str(key): item for key, item in inflight.items()
                    if isinstance(key, str) and isinstance(item, (bool, int, float, str))
                }
            update_ids = value.get("toc_update_ids")
            if isinstance(update_ids, dict):
                self.toc_update_ids = {
                    str(key): str(item) for key, item in update_ids.items()
                    if isinstance(key, str) and isinstance(item, (int, str))
                }
        except FileNotFoundError:
            pass
        except (OSError, ValueError) as exc:
            self.error = f"无法读取界面偏好（{self.path}）：{exc}"

    def _payload(self) -> dict[str, Any]:
        payload: dict[str, Any] = {"schema_version": 1, "theme_mode": self.theme_mode}
        if self.target_labels:
            payload["target_labels"] = dict(self.target_labels)
        if self.recent_targets:
            payload["recent_targets"] = self.recent_targets
        if self.pinned_groups:
            payload["pinned_groups"] = self.pinned_groups
        if any(self.upload_profiles.values()):
            payload["upload_profiles"] = self.upload_profiles
        if any(self.page_options.values()):
            payload["page_options"] = self.page_options
        if any(self.page_profiles.values()):
            payload["page_profiles"] = self.page_profiles
        if any(self.page_scan_scopes.values()):
            payload["page_scan_scopes"] = self.page_scan_scopes
        if self.shared_message_source:
            payload["shared_message_source"] = self.shared_message_source
        if self.shared_source_dir or self.shared_source_path:
            payload["shared_source_dir"] = self.shared_source_dir
            payload["shared_source_path"] = self.shared_source_path
        if self.shell_options:
            payload["shell_options"] = self.shell_options
        if self.download_options:
            payload["download_options"] = self.download_options
        if self.forward_options:
            payload["forward_options"] = self.forward_options
        if self.inflight_options:
            payload["inflight_options"] = self.inflight_options
        if self.toc_update_ids:
            payload["toc_update_ids"] = self.toc_update_ids
        return payload

    def get_page_options(self, name: str) -> dict[str, Any]:
        return dict(self.page_options.get(str(name), {}))

    def get_page_scan_scope(self, name: str) -> dict[str, Any]:
        return dict(self.page_scan_scopes.get(str(name), {}))

    def get_shared_message_source(self) -> dict[str, Any]:
        return dict(self.shared_message_source)

    def save_shared_message_source(self, target: Mapping[str, Any] | None) -> bool:
        """Remember the last source selected in the merged Message Manager."""
        cleaned: dict[str, Any] = {}
        if isinstance(target, Mapping) and target.get("chat_id"):
            try:
                cleaned = validate_source_target(dict(target))
            except ValueError:
                cleaned = {}
        if cleaned == self.shared_message_source:
            return True
        previous = self.shared_message_source
        self.shared_message_source = cleaned
        return self._atomic_save(lambda: self.__dict__.__setitem__("shared_message_source", previous))

    def save_page_scan_scope(self, name: str, values: Mapping[str, Any]) -> bool:
        """Remember the history-scan scope of one workbench page."""
        if self.error:
            return False
        name = str(name)
        if name not in self.page_scan_scopes:
            return False
        cleaned = {
            str(key): item for key, item in dict(values or {}).items()
            if isinstance(key, str) and isinstance(item, (bool, int, float, str))
        }
        previous = self.page_scan_scopes[name]
        if cleaned == previous:
            return True
        self.page_scan_scopes[name] = cleaned
        try:
            atomic_write_json(self.path, self._payload())
        except Exception as exc:
            self.page_scan_scopes[name] = previous
            write_app_log(
                "WARNING",
                f"保存页面扫描范围失败（{self.path}）：{exc}",
                source="preferences",
            )
            return False
        return True

    def save_page_options(self, name: str, values: Mapping[str, Any]) -> bool:
        """Remember the formatting rules of one workbench page."""
        if self.error:
            return False
        name = str(name)
        if name not in self.page_options:
            return False
        cleaned = {
            str(key): item for key, item in dict(values or {}).items()
            if isinstance(key, str) and isinstance(item, (bool, int, float, str))
        }
        previous = self.page_options.get(name, {})
        if cleaned == previous:
            return True
        self.page_options[name] = cleaned
        try:
            atomic_write_json(self.path, self._payload())
        except Exception as exc:
            self.page_options[name] = previous
            write_app_log(
                "WARNING",
                f"保存页面格式选项失败（{self.path}）：{exc}",
                source="gui/preferences",
            )
            return False
        return True

    def _atomic_save(self, restore: Callable[[], None]):
        try:
            atomic_write_json(self.path, self._payload())
        except Exception as exc:
            restore()
            write_app_log(
                "WARNING",
                f"保存界面偏好失败（{self.path}）：{exc}",
                source="gui/preferences",
            )
            return False
        return True

    def save_shared_source(self, enabled: bool, path: str = "") -> bool:
        """Persist the shared source-directory switch for image/video/mixed."""
        if self.error:
            return False
        enabled = bool(enabled)
        path = str(path or "").strip()
        if self.shared_source_dir == enabled and self.shared_source_path == path:
            return True
        previous = (self.shared_source_dir, self.shared_source_path)
        self.shared_source_dir, self.shared_source_path = enabled, path

        def restore():
            self.shared_source_dir, self.shared_source_path = previous

        return self._atomic_save(restore)

    def set_page_profile(self, page: str, name: str, payload: dict | None) -> bool:
        """Save or delete a named configuration profile for toc/title."""
        if self.error:
            return False
        page = str(page)
        name = str(name or "").strip()
        if page not in self.page_profiles or not name:
            return False
        previous = self.page_profiles[page]
        updated = previous.copy()
        if payload is None:
            updated.pop(name, None)
        else:
            cleaned = {
                str(k): v for k, v in dict(payload).items()
                if isinstance(k, str) and isinstance(v, (bool, int, float, str))
            }
            if not cleaned:
                return False
            updated[name] = cleaned
        if updated == previous:
            return True
        self.page_profiles[page] = updated
        if not self._atomic_save(lambda: self.page_profiles.__setitem__(page, previous)):
            self.page_profiles[page] = previous
            return False
        return True

    def get_shell_options(self) -> dict[str, Any]:
        return dict(self.shell_options)

    def save_shell_options(self, values: Mapping[str, Any]) -> bool:
        """Persist tray / floating monitor switches."""
        if self.error:
            return False
        cleaned = {
            str(key): item for key, item in dict(values or {}).items()
            if isinstance(key, str) and isinstance(item, (bool, int, float, str))
        }
        if cleaned == self.shell_options:
            return True
        previous = self.shell_options
        self.shell_options = cleaned
        return self._atomic_save(lambda: self.__dict__.__setitem__("shell_options", previous))

    def get_download_options(self) -> dict[str, Any]:
        return dict(self.download_options)

    def save_download_options(self, values: Mapping[str, Any]) -> bool:
        """Persist media download directory and switches."""
        if self.error:
            return False
        cleaned = {
            str(key): item for key, item in dict(values or {}).items()
            if isinstance(key, str) and isinstance(item, (bool, int, float, str))
        }
        if cleaned == self.download_options:
            return True
        previous = self.download_options
        self.download_options = cleaned
        return self._atomic_save(lambda: self.__dict__.__setitem__("download_options", previous))

    def get_forward_options(self) -> dict[str, Any]:
        return dict(self.forward_options)

    def save_forward_options(self, values: Mapping[str, Any]) -> bool:
        """Persist message forward mode and destination."""
        if self.error:
            return False
        cleaned = {
            str(key): item for key, item in dict(values or {}).items()
            if isinstance(key, str) and isinstance(item, (bool, int, float, str))
        }
        if cleaned == self.forward_options:
            return True
        previous = self.forward_options
        self.forward_options = cleaned
        return self._atomic_save(lambda: self.__dict__.__setitem__("forward_options", previous))

    def get_inflight_options(self) -> dict[str, Any]:
        return dict(self.inflight_options)

    def save_inflight_options(self, values: Mapping[str, Any]) -> bool:
        """Persist unconfirmed-upload page options such as silent auto-resend."""
        if self.error:
            return False
        cleaned = {
            str(key): item for key, item in dict(values or {}).items()
            if isinstance(key, str) and isinstance(item, (bool, int, float, str))
        }
        if cleaned == self.inflight_options:
            return True
        previous = self.inflight_options
        self.inflight_options = cleaned
        return self._atomic_save(lambda: self.__dict__.__setitem__("inflight_options", previous))

    def get_toc_update_ids(self, key: str) -> str:
        return str(self.toc_update_ids.get(str(key), "") or "")

    def save_toc_update_ids(self, key: str, value: str) -> bool:
        """Remember the last updated directory message ID(s) for one target."""
        if self.error:
            return False
        cleaned = str(value or "").strip()
        previous = dict(self.toc_update_ids)
        if cleaned:
            self.toc_update_ids[str(key)] = cleaned
        else:
            self.toc_update_ids.pop(str(key), None)
        if previous == self.toc_update_ids:
            return True
        return self._atomic_save(lambda: self.__dict__.__setitem__("toc_update_ids", previous))

    def set_upload_profile(self, kind: str, name: str, fields: dict | None):
        if self.error:
            raise ValueError(self.error)
        name = name.strip()
        if not name or kind not in self.upload_profiles:
            raise ValueError("请填写有效的上传方案名称。")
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

    def save_theme(self, mode):
        if self.error:
            raise ValueError(self.error)
        if mode not in ("dark", "light"):
            raise ValueError("无效的主题模式")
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
                f"保存 Telegram 目标名称缓存失败（{self.path}）：{exc}",
                source="gui/preferences",
            )
            return False
        return True

    def remember_target(self, target):
        if self.error:
            return
        target = validate_source_target(dict(target))
        previous = self.recent_targets
        updated = [target, *(entry for entry in previous if entry != target)][:MAX_RECENT_TARGETS]
        if updated == previous:
            return
        self.recent_targets = updated
        try:
            atomic_write_json(self.path, self._payload())
        except (OSError, RuntimeError) as error:
            self.recent_targets = previous
            write_app_log("WARNING", f"保存最近 Telegram 目标失败：{error}", source="gui/preferences")

    def set_group_pinned(self, chat_id: int, title: str, *, pinned: bool) -> None:
        if self.error:
            raise ValueError(self.error)
        if chat_id >= 0:
            raise ValueError("群组 Chat ID 必须为负整数")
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
            return "未配置"
        chat_id = target.get("chat_id")
        topic_id = target.get("forum_topic_id")
        mode = str(target.get("target_mode", "forum_topic") or "forum_topic")
        labels = self.get_target_label(target)
        chat_text = labels.get("chat_title") or (str(chat_id) if chat_id else "未配置")
        if mode == "channel":
            return f"{chat_text}（频道）" if labels.get("chat_title") else str(chat_id or "未配置")
        topic_text = labels.get("topic_name") or (str(topic_id) if topic_id else "")
        return f"{chat_text} / {topic_text}" if topic_text else chat_text
