# 更新记录

## 2.5.64-workbuddy

- `primitives.py`：`NavItem` 窄栏 `_compact_height=52`（图标 top+6 高 20、文字区 `compact_label_rect` top+28 高≥14 居中，11px 字），`_compact_badge_pill` 实色圆角数字角标位于图标右上肩；`NavList` 分组 spacer 窄栏 6px、行间距 1px、左右边距 4px；`RoundedSpinBox` 边框改 `border_subtle`/focus `accent`。
- `sidebar.py`：永久窄栏模式（`set_collapsed(...)` 恒 `collapsed=True`、`setFixedWidth(72)`，`collapse_btn` 恒隐藏），品牌区仅显示居中 `brand_mark`，账号文字列/状态圆点/版本号隐藏，头像与主题按钮经 Fixed-0 spacer 精确居中；`status_box` `compact="true"`，头像改 32×32 逻辑尺寸并按 `devicePixelRatioF()` 生成物理像素 `QPixmap`（`setDevicePixelRatio`）原生分辨率抗锯齿绘圆，`showEvent` 按实际屏幕 DPR 重绘；品牌容器 `sidebarBrandBox`、导航 `navList`、底部容器 `sidebarFooter` 背景透明继承 `sidebarFrame`（修复底部 `bg_base` 色块接缝）。
- `main_window.py`：右侧 `work_column` 顶部固定 32px `appHeaderBar`（`header_page_label` 面包屑 + 右侧 `headerAccountChip` 含状态点/完整昵称/完整 `@用户名`/`header_login_btn`）；`_sync_sidebar_density` 与 `_toggle_sidebar_collapsed` 恒保持 72px 窄栏；新增消息管理分类浮层 `_mm_flyout`（`mmCategoryFlyout`，宽 196，包含 reparent 自 `message_manager.tab_buttons` 的 5 个分类按钮，点击 `mm_item` 开合、切分类后关闭、点击外部或切其他主导航行自动关闭，`eventFilter`/`resizeEvent` 维护定位），顶栏标题 `_sync_header_page_title` 显示 `消息管理 · 当前分类`；`_apply_native_window_chrome` DWM attr 20/19 深色标题栏、attr 33 圆角。
- `message_manager.py`：分类移入侧栏后正文零常驻标签行（`seg_frame` 隐藏仅存 `tab_buttons` 字典，`action_card` 标题标签隐藏且布局高度 0）；页头仅留单行副标题说明（`eyebrow`/`title` 隐藏，`subtitle` 不换行）；`scan_card` 边距 `(8,4,8,4)`、`scan_status` 移入卡片 `header` 右侧，宽（`width >= 1040`）时来源 4 控件与 `scan_bar`/`extract_button`/`options_toggle` 合并为同一 `scan_row` 单行（`_set_compact_source_split`），窄时两行且 `extract/options` 始终为 `scan_row` 直接子项保持顺序契约；隐藏 `scan_bar.scope_label`、按钮 `denseScan="true"` 紧凑内边距；内嵌页 `scroll_widget` 与 `download/forward` 根布局统一 `(4,0,4,0)` 边距 + `spacing=0`，内嵌预览卡 `embedded="true"` 去双层卡片框与内边距，`stack`/`content_stack` 布局默认 9px 边距清零，底部 footer 宿主统一底边距 4 且 `info_bar` 固定高度底对齐（四页预览卡与 footer 位置/尺寸严格一致）；`history` 容器边距同步。
- `theme.py` / `assets.py`：新增 `_polish_modern_v2564` 覆盖层（浅 hairline 卡片、无边框 tonal 按钮、纯色 `#primaryButton`、`_mmCategoryFlyout` 左对齐菜单与选中高亮样式、`surfaceCard[embedded="true"]` 透明无边框、`denseScan` 紧凑按钮、侧栏容器透明规则、`modeOptionCheck` 去底色条 + SVG 圆环、内置标题 `QGroupBox`、顶栏与账号胶囊样式；移除所有会破坏 `NoButtons` 行框宽度的 `QAbstractSpinBox` 框体 QSS）；`assets.py` 增 `spin-up`/`spin-down` SVG 备用。
- `inflight.py`：垂直 sizePolicy 改 `Ignored`，保证 880×580 最小窗口下工作区纵向滚动最大值仍为 0。设置页 `staging_cleanup_days` 与三个缓存上限改用 `RoundedSpinBox`。
- 测试：`test_narrow_rail_v2564.py` 更新永久窄栏断言并新增侧栏分类浮层与预览扩容断言；同步 `test_enhanced_ui.py`、`test_login_status.py`、`test_ui_polish_v2563.py` 断言；版本同步 `2.5.64-workbuddy`。

## 2.5.63-workbuddy

- `telegram_target_editor.py`：`QFormLayout` 改 4 列 `QGridLayout` 两列并排（0/1/2/3 列），`target_mode` 宽 128~200、三个输入框 min 164 / max 280，`_update_visibility` 同步切换 label/field 显隐。
- `cards.py`：`StatCard` 增加 `compact: bool = False` 参数（紧凑边距 12/9、spacing 3、`value_label` property `compact="true"`、副标题不换行）；`history.py` 三卡传 `compact=True`；`theme.py` `_polish_v263` 增加 `QLabel#statValue[compact="true"]` 19px 样式与 `scanScopeMode/Unit/Count` 下拉内边距收窄规则。
- `main_window.py`：`_sync_sidebar_density` 改为始终 `nav_sidebar.set_collapsed(False)`；`workspace_scroll` 横向 `ScrollBarAlwaysOff`；`stack` 水平 sizePolicy 改 `Ignored` 防外层撑宽。`home.py` `task_metrics` 分隔符改 `" · "` 避免窄宽溢出。
- `scan_scope.py`：`_fit_combo_width` 先 `ensurePolished()` 再按 `sizeHint().width() - widest` 实测 QSS chrome 计算固定宽（`max(116, widest + chrome + 6)`），`scope_label` 固定 80、`count_spin` 固定 108。
- `message_manager.py`：`source_lbl` 宽 80，`source_name_label` 改 `Expanding` + `addWidget(..., 1)`、minW 80，移除 `source_row` 末尾多余 `addStretch`；`scan_bar` 移到独立 `scope_row`，`extract_button`/`options_toggle` 留在 `self.scan_row` 左对齐（保持 `scan_row` 索引顺序与按钮同排断言）。
- 测试：新增 `tests/test_ui_polish_v2563.py`；`test_ui_refresh_regressions.py` 侧栏折叠与工作区横向滚动断言同步更新；版本同步 `2.5.63-workbuddy`。

## 2.5.62-workbuddy

- 防横向截断：10 个设置子面板与 `upload.py` 的 `QScrollArea` 统一 `setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)`；`message_manager.py` 将 `scan_status` 移到独立状态行；`scan_scope.py` 下拉宽度按 `fontMetrics` 计算；`main_window.py` `stack.setMinimumWidth(0)`；`environment_license_panel.py` `repo_link.setWordWrap(True)`。
- 悬浮窗：`gui/floating_monitor.py` 重写为四行信息架构 + `paintEvent` 圆角抗锯齿卡片（支持浅色/深色 `THEME`）+ 文字小按钮（`compact_button`/`open_main_button`/`hide_button`，避开 `close_button` 命名）+ `set_compact`/`toggle_compact` 双击折叠 + `refresh_theme()` 并接入 `main_window.refresh_theme`；`theme.py` 新增 `floatingMonitor`/`floatingProgress`/`floatingChipButton` QSS。
- 设置页：`gui/pages/settings.py` 增加 `_SettingsNavDelegate` 与 `_DIRTY_NAV_ROLE` 绘制未保存橙点（`nav_list` 宽 164、横向禁滚）；底部 `settingsSaveBar` 吸底卡片，`btn_save` 显示脏分类数、`btn_revert` 改「放弃更改」。`upload_panel.py` 顶栏合并、按钮改名 `视频参数/图片参数/混合参数`、数字框恢复 `UpDownArrows`。
- 标题样式：`caption_styles.py` `CaptionStyleRow` 保留 `QCheckBox` 字典接口，样式改 `captionStyleChip` 胶囊开关；`directory_title_panel.py` 预览改 `previewCard` 卡片（`title_preview_label.text()` 格式保持不变）。
- 未确认与概览：`inflight.py` 外边距收窄、手动 5 按钮分两行、历史标题说明更新；`theme.py` `assets.py` 新增 `radio-unchecked`/`radio-checked` 矢量 SVG（`_mode_radio_indicator` 带无资源回退）；`home.py` 快捷操作改 `compactButton`、3+3 卡片 `resizeEvent` 自适应折行、去重复信号连接；版本同步 `2.5.62-workbuddy`。

## 2.5.61-workbuddy

- B 组转发防重复：`telegram/message_forward.py` 新增 `ForwardResult.uncertain` / `partial_albums`，`_is_uncertain_submit_error` 区分「提交结果未确认」（超时、断连、5xx 等）与确定性业务错误；删除非 Album 超时逐条重发；未确认批次与部分送达 Album 的已发源 ID 写入 `done_ids` / `on_batch_done`；`gui/main_window.py` `_forward_finished` 检测未确认或部分 Album 时取消自动关窗并弹出防重复指引。
- A 组自动重发与结案：新增 `upload/history_store.py`（per-path `RLock` + `mutate_json` / `SKIP_WRITE`）、`upload/resend_service.py`（Qt-free `settle_auto_resend_records`、`AutoResendBatch`）、`gui/review_worker.py`（`ReviewTaskWorker`）；`upload/auto_resend.py` 增加 `refund_attempt` 与 `normalize_root` 规范化；`main_window.py` `_reconcile_inflight` / `_auto_resend_unresolved` 后台执行（保留 `_run_sync=True` 测试入口），`_apply_auto_resend_outcomes` 一次性批量 `queue.refresh_reviews`；`upload/queue_store.py` `_review_updates` 支持记录列表并批量匹配 `NEEDS_REVIEW` 任务。
- C 组状态与限流：`gui/pages/inflight.py` 历史状态优先读 `resolved`（人工缺省 True、自动回退关键词），手动/自动「未处理」计数合并，`_item_paths` / `_summary` / `_source_text` / `_target_text` 委托 `resend_service`；二选一改为 `QRadioButton` 并在 `gui/theme.py` 增加 `QRadioButton#modeOptionCheck` 样式；`telegram/rate_limit.py` 增加 `_OTHER_WRITE_TYPES` 文案分支、`RequestPacer` 加 `RLock` 与 `interval` property、`call_paced` 的 `extra_wait` 仅首次附加。
- D 组去冗余与目录清理：`config/paths.py` 新增 `format_version_label` / `format_window_title`，`gui/main_window.py` `_window_title` 与 `gui/components/sidebar.py` `version_label` 统一调用（移除两份硬编码映射）；`source-release/make_source_zip.py` 改为读取 `VERSION`；225 个旧构建目录移至仓库外 `archive-tdlib-builds/`，7 个根目录临时截图同步归档。
- 测试：更新 `tests/test_message_forward.py`、`tests/test_auto_resend.py`、`tests/test_audit_regressions.py`、`tests/test_inflight_two_columns.py`、`tests/test_forward_pacing_unified.py`，覆盖部分 Album 续转不重复不拆组、超时绝不逐条重发、失败退回预算、需重扫标黄、批量恢复匹配、resolved 优先、extra_wait 单次与编辑类限流文案；版本同步 `2.5.61-workbuddy`。

## 2.5.60-workbuddy

- 核对页两栏改为等宽（1:1）并调换位置：左「自动处理记录」、右「手动处理记录」。
- 两栏「刷新列表」按钮统一移到卡片顶部标题行；选择框在上、处理记录在下，`QCheckBox#modeOptionCheck` 勾选框指示器与提示文字统一为 13px。
- 自动处理历史与人工处理历史均支持双击行查看完整详情（`_show_history_entry`），详情文本可选中复制。
- `tests/test_inflight_two_columns.py` 新增等宽/位置/顶部刷新与自动历史双击详情用例；`VERSION`、`sidebar.py`、`main_window.py`、`RELEASE_NOTES.md`、`source-release/make_source_zip.py` 同步至 `2.5.60-workbuddy`。

## 2.5.59-workbuddy

- 核对页双栏二选一：`gui/pages/inflight.py` 改为左右两栏（7:5），左「手动处理记录」卡片内置 `manual_mode_check` 与待核对表（`self.table`）、人工处理历史表（`self.manual_history_table`）及全部手动操作按钮，右「自动处理记录」卡片内置 `auto_resend_check` 与系统自动重发历史（`self.auto_history_table`）及「刷新」；移除顶部紫色策略条与 `_show_history_dialog` 弹窗，`_on_mode_changed` 保证两卡互斥且始终选中一项；`gui/theme.py` 新增 `QCheckBox#modeOptionCheck` 统一选择条样式。
- 状态标签：三张表首列「处理状态」以 `THEME.success_bg/success_text` 渲染绿色「已处理」、`THEME.warning_bg/warning_text` 渲染黄色「未处理」；自动历史中「达到上限」「结案失败」判定为未处理；`refresh_theme` 同步重绘状态颜色。
- 人工处理历史：`upload/manual_review.py` 新增 `load_history` / `append_history`（`data/state/manual_review_history.json`，保留 200 条）；`gui/main_window.py` `_reconcile_inflight` 成功后写入人工处理动作。
- 布局收紧：底部操作按钮全部并入手动处理栏并紧凑左对齐；`_apply_column_visibility` 按各表实际宽度隐藏次要列；`self.table` 首列新增「处理状态」并携带 UserRole，其余列顺延一位；页面 `sizePolicy` 设为水平 Ignored，避免宽表撑大共享页面栈导致其他页面最小尺寸溢出。
- 测试：`tests/test_inflight_two_columns.py` 覆盖双栏标题、互斥二选一、操作按钮归属、人工历史容量与绿/黄状态；`VERSION`、`sidebar.py`、`RELEASE_NOTES.md`、`gui/main_window.py`、`source-release/make_source_zip.py` 同步至 `2.5.59-workbuddy`。

## 2.5.58-workbuddy

- 移除中间目标弹窗：删除 `gui/dialogs/target_dialog.py` 及其导出，`gui/main_window.py` 统一通过 `_pick_target` / `_remember_picked_target` 直接打开 `TargetPicker(target_mode="all")`；`_edit_target` 按媒体类型写回 `telegram.<kind>` 的活动目标字段、刷新扫描与标签，未变更目标仅刷新名称缓存。
- 来源核对迁移：`gui/dialogs/target_picker.py` 新增 `source_mode` 与 `_confirm_selection` / `_source_verified`，选中来源后由 `TargetLookupWorker.verify_source` 在后台核对；`TargetRejected` 弹「来源不可用」提示，网络/超时错误回退缓存名称；状态文案去掉「返回上传目标窗口」。
- 测试：`tests/test_source_selection.py` 改为 `SourceTargetPickerTests` 覆盖在线核对、离线回退、失效来源警告、后台线程、超时降级与普通群组；`tests/test_telegram_targets.py` 与 `tests/test_ui_refresh_regressions.py` 改为验证 `_pick_target` / `_edit_target` 的目标写入、取消与扫描失效。
- `VERSION`、`sidebar.py`、`RELEASE_NOTES.md`、`gui/main_window.py`、`source-release/make_source_zip.py` 同步至 `2.5.58-workbuddy`。

## 2.5.57-workbuddy

- 统一目标选择：`gui/dialogs/target_dialog.py` 合并「查找频道…」「查找群组和话题…」为「查找目标…」并统一调用 `TargetPicker(target_mode="all")`；`gui/pages/title_editor.py`、`gui/pages/toc.py` 合并来源/发送目标拆分按钮为「查找目标…」「选择目标…」；`gui/pages/message_manager.py` 共享来源按钮直接请求 `all`；`gui/main_window.py` 三个来源/目标入口统一走合并选择器。
- 常用目标：`gui/dialogs/target_picker.py` 将「常用群组」「固定此群组」及相关状态文案改为「常用目标」「固定此目标」，固定列表按最近目标/在线结果保留频道与普通群组类型；`RELEASE_NOTES.md`、`VERSION`、`sidebar.py`、`main_window.py`、`source-release/make_source_zip.py` 同步至 `2.5.57-workbuddy`。
- 测试：更新 `tests/test_telegram_targets.py`、`tests/test_source_selection.py`、`tests/test_source_card.py`、`tests/test_title_editor.py`、`tests/test_directory_message.py`，新增常用目标频道直接选中回归。

## 2.5.56-workbuddy

- 核对策略迁移：`gui/pages/inflight.py` 新增「未确认结果按未发送处理，自动重发」复选框与策略横幅、自动处理记录查看对话框；`gui/preferences.py` 新增 `inflight_options` / `get_inflight_options` / `save_inflight_options`；`gui/settings/advanced_panel.py` 移除自动只读核对复选框；`resources/default_config.toml` 保留 `auto_reconcile` 作为旧配置迁移回退。
- 静默自动重发：`upload/auto_resend.py` 新增 `resend_key` / `record_attempt` / `reset_key` / `reset_all_counts` / `load_history` / `append_history`（上限 2 次、历史 200 条，持久化 `data/state/auto_resend_state.json`）；`gui/main_window.py` 用 `_auto_resend_unresolved` 替换仅结案的 `_resend_unresolved_by_default`，结案后自动 `refresh_reviews` + `sync_reconciled_album` + `restore` + `set_paused(False)` 恢复队列，全程无对话框。
- 测试：`tests/test_auto_resend.py` 新增 6 项回归（key 稳定性、次数上限、历史容量、页面选项持久化、静默结案与恢复、超限保留保护）；更新 `tests/test_qr_login_and_reconcile_option.py` 中高级面板断言。
- `VERSION`、`sidebar.py`、`RELEASE_NOTES.md`、`gui/main_window.py`、`source-release/make_source_zip.py`：升级至 `2.5.56-workbuddy`。

## 2.5.55-workbuddy

- 扫码登录：`config/loader.py` 新增 `LOGIN_QR_ENABLED`（`[login] qr_enabled`）；`telegram/tdlib_common.py` 的 `login()` 支持 `requestQrCodeAuthentication`、二维码链接回调、过期自动刷新、切换手机号与取消；`gui/dialogs/qr_login_dialog.py` 新增本地二维码渲染（`qrcode` + Pillow，离线）与登录链接对话框；`gui/events.py` 的 `AuthBridge` / `GuiConsoleUI` 增加 `qr_requested` / `qr_hidden` / `qr_mode`，`gui/main_window.py` 与 `gui/dialogs/target_picker.py` 接入扫码对话框；`gui/settings/telegram_panel.py` 新增登录方式单选；`requirements.txt` / `requirements-lock.txt` 增加 `qrcode`。
- 上传核对开关：`config/loader.py` 新增 `UPLOAD_AUTO_RECONCILE`（`[upload_retry] auto_reconcile`）；`gui/settings/advanced_panel.py` 新增「上传待核对时自动只读核对」；`gui/main_window.py` 关闭时通过 `_resend_unresolved_by_default` 将待核对记录按未送达结案允许重发，并同步立即中断提示与「未确认上传」页说明。
- 测试：`tests/test_qr_login_and_reconcile_option.py` 新增 6 项回归（扫码请求与链接展示、过期刷新、手机号模式、信号桥、离线二维码渲染、设置项读写）。
- `VERSION`、`sidebar.py`、`RELEASE_NOTES.md`、`gui/main_window.py`、`source-release/make_source_zip.py`：升级至 `2.5.55-workbuddy`。

## 2.5.54-workbuddy

- 转发进度断点：`telegram/forward_progress.py` 新增 `ForwardProgress` / `ForwardProgressStore` / `progress_key`，按 来源+话题+目标+话题+发送模式+勾选消息集合 生成任务标识，原子持久化到 `data/state/forward_progress.json`。
- 转发后端：`telegram/message_forward.py` 新增 `ForwardPaused`、`ForwardResult.skipped_done`，`forward_messages` 支持 `already_forwarded` / `on_batch_done` / `pause`；Albums 整组记账，单条批逐项剔除已送达消息，每批成功立即回调写盘。
- 暂停与续转：`gui/forward_worker.py` 新增 `pause_event` / `request_pause` / `paused` 信号，当前批完成后暂停；`gui/pages/message_forward.py` 新增「暂停」按钮、右键放弃进度菜单与 `set_paused`；`gui/main_window.py` 载入/写盘/清理进度，暂停、取消、失败时给出续转提示，全部成功清除进度。
- 测试：`tests/test_forward_progress.py` 新增 5 项回归（key 稳定性、存储容错、断点跳过与逐批回调、Album 原子进度、暂停后续转不重复）。
- `VERSION`、`sidebar.py`、`RELEASE_NOTES.md`、`gui/main_window.py`、`source-release/make_source_zip.py`：升级至 `2.5.54-workbuddy`。

## 2.5.53-workbuddy

- 扫描断点续扫：`telegram/forward_checkpoint.py` 新增 `ForwardScanCheckpoint` / `ForwardCheckpointStore` / `checkpoint_key`，原子持久化到 `data/state/forward_scan_checkpoint.json`；`fetch_raw_messages` 新增 `checkpoint` / `on_checkpoint` 参数，限流超限或取消时保存游标、已收集 raw、raw_seen、active_album 与 group_keys，完成时清除。
- GUI 集成：`gui/pages/message_manager.py` 新增 `set_forward_checkpoint_seen`、按钮右键放弃断点菜单与 `forward_checkpoint_reset_requested`；`gui/main_window.py` 启动时同步断点状态，扫描时按来源+话题+范围加载/失效断点，失败与取消后提示续扫。
- 扫描失败提示：`_forward_failed` 扫描阶段标题改「读取消息列表失败」并附断点续扫指引。
- 测试：`tests/test_forward_checkpoint.py` 新增 5 项回归（key 与失效、存储容错、限流中断后续扫与全量一致、取消中断与范围不匹配、跨页 Album 状态）。
- `VERSION`、`sidebar.py`、`RELEASE_NOTES.md`、`gui/main_window.py`、`source-release/make_source_zip.py`：升级至 `2.5.53-workbuddy`。

## 2.5.52-workbuddy

- 限流退避收敛：`telegram/rate_limit.py` 的 `RequestPacer.wait` 支持一次性 `extra`，`call_paced` 支持 `extra_wait` 并按 `@type` 区分转发/扫描提示文案；`telegram/message_forward.py` 移除 `current_interval` / `stable_batches` / `on_rate_limit` 第二套退避，节奏完全由 `call_paced` 单一负责。
- Album 比例补等待：`forward_messages` 对 `len(batch) > opts.batch_size` 的 Album 批次计算 `pacer.interval * (len(batch)/opts.batch_size - 1)` 的一次性额外等待，不改变持久 `pacer.interval`。
- 限流超限即停：`RateLimitWaitExceeded` 时整批记为失败并 `break`，不再发送后续批次。
- 界面口径：`gui/settings/forward_options_panel.py` 更新节奏、自定义每批条数与间隔的 tooltip；`MAX_BATCH_SIZE` 与预设注释同步修正。
- 测试：`tests/test_forward_pacing_unified.py` 新增 5 项回归（Album 比例等待、超限即停、单一退避、文案区分、零间隔 extra_wait）。
- `VERSION`、`sidebar.py`、`RELEASE_NOTES.md`、`gui/main_window.py`、`source-release/make_source_zip.py`：升级至 `2.5.52-workbuddy`。

## 2.5.51-workbuddy

- 自动只读核对：`upload/auto_reconcile.py` 新增 `verify_delivery` / `auto_reconcile_record` / `auto_reconcile_all`，基于 journal 的目标、message_ids 与 item_results 通过 TDLib `getMessage` 只读核实，全量存在则自动 `CONFIRMED` 结案，全部明确不存在则自动 `mark_not_sent`，部分存在或查询受限保守转人工；`gui/pages/inflight.py` 新增「自动核对 / 自动核对全部」按钮与后台线程信号，`gui/main_window.py` 在 `NEEDS_REVIEW` 后自动触发静默核对并同步队列与上传页。
- 减少 UNKNOWN：`telegram/tdlib_common.py` 的中间 `persist_delivery` 由 `UNKNOWN` 改为同样受 `UNRESOLVED` 保护的 `SUBMITTED`；`wait_for_send_results` 取消分支增加 1.5 秒内已派发更新的结案宽限。
- 限流识别：`telegram/send_result.py` 的 `flood_wait_seconds` 与 `SendRequestRejected.rate_limited`、`upload/delivery.py` 的 `flood_wait` / `album_retry_delay` 识别 TDLib `400: Too Many Requests: retry after N`，使 `TargetSendGate` 正确按目标冷却退避并允许整组限流重试。
- 测试：`tests/test_auto_reconcile.py` 新增只读核对判定、结案失败保守保留、400 限流识别、SUBMITTED 保护等 13 项回归；关键回归 256 passed, 1 skipped。
- `VERSION`、`sidebar.py`、`RELEASE_NOTES.md`、`gui/main_window.py`、`source-release/make_source_zip.py`：升级至 `2.5.51-workbuddy`。

## 2.5.50-workbuddy

- 上传预览路径列：`gui/preview_tree.py` 新增 `elide_path_keep_filename` 与 `PathColumnDelegate`；`gui/pages/upload.py` 为第 3 列安装该委托，长路径省略前置目录而保留末尾文件名与扩展名，完整路径保留在 tooltip。
- 测试：`tests/test_upload_inline_options_and_preview.py` 新增路径列省略策略与委托显示回归用例。
- `VERSION`、`sidebar.py`、`RELEASE_NOTES.md`、`gui/main_window.py`、`source-release/make_source_zip.py`：升级至 `2.5.50-workbuddy`。

## 2.5.49-workbuddy

- 限流容错：`telegram/rate_limit.py` 新增 `RateLimitWaitExceeded`（继承 `TDLibError` 且保留 `retry_after`），等待超过 `max_wait` 时给出明确的超时上限提示而非取消异常；`call_paced` 对只读查询白名单的 `TimeoutError` 重试 1~2 次（排除 `submitted=True` 与写请求）；`rate_limit_seconds` 对无秒数限流返回 `DEFAULT_NO_SECONDS_BACKOFF = 5.0`。
- 转发修复：`telegram/message_forward.py` 通过 `on_rate_limit` 回调驱动外层退避，移除中文进度文本匹配；逐条核验仅对瞬时错误（超时/连接/5xx）触发，确定性拒绝直接整批记失败；`gui/pages/message_forward.py` 的 `forward_options()` 数值解析增加异常回退。
- 偏好保存：`gui/settings/forward_options_panel.py` 与 `download_options_panel.py` 新增 `save_failed` 信号与 `can_save` 守卫，检查写盘返回值并在 `SettingsPage` 状态栏提示；`forward_options_panel.py` 预设模式下隐藏自定义输入框并显示「当前生效」节奏；设置页「转发方式」改为 `mode_display_label` 只读展示，发送模式统一由转发页维护并联动刷新。
- 冗余清理：`resources/default_config.toml` 与 `config/loader.py` 删除死配置 `[forward]`、`[download] by_album/skip_existing`，`gui/settings/base.py` 移除未连接的 `changed` 信号；`gui/settings/advanced_panel.py` 新增「Telegram 限流与写回节奏」折叠区，可编辑 `title_edit_interval_seconds`、`history_scan_interval_seconds`、`rate_limit_max_wait_seconds`。
- 测试：`tests/test_scan_rate_limit_backoff.py` 新增超时只读重试、写请求不重放、限流超时与无秒数退避用例；`tests/test_message_forward.py` 更新逐条核验条件并新增确定性错误不重试、自定义速度可见性断言；`tests/test_message_manager.py` 适配只读方式展示。
- `VERSION`、`sidebar.py`、`RELEASE_NOTES.md`、`gui/main_window.py`、`source-release/make_source_zip.py`：升级至 `2.5.49-workbuddy`。

## 2.5.48-workbuddy

- Album 整组原子转发：`telegram/message_forward.py` 重写 `forward_batches`，Album 单独成批、绝不按 `max_size` 拆分、不与单条或其他 Album 混批；`forward_messages` 对 Album 批次禁用逐条重试、禁用 `remove_caption`、整组受保护/部分失败时整组记失败；`fetch_raw_messages` 与 `forward_items` 保证扫描和筛选不会截断或残缺 Album。
- 整组原子勾选：`gui/pages/message_forward.py` Album 子行移除 `ItemIsUserCheckable`，父行状态为唯一来源并强制同步所有子行，`selected_items()` 兜底剔除不完整 Album；`gui/dialogs/forward_detail_dialog.py` 新增 `readonly` 只读详情模式；相关提示与 `gui/settings/forward_options_panel.py` 说明同步更新。
- 测试：`tests/test_message_forward.py` 新增 Album 不拆分/不混批、不逐条重试、受保护整组跳过、部分响应整组失败、副本保留说明、扫描与筛选不截断 Album、UI 整组勾选等回归用例。
- `VERSION`、`sidebar.py`、`RELEASE_NOTES.md`、`gui/main_window.py`、`source-release/make_source_zip.py`：升级至 `2.5.48-workbuddy`。

## 2.5.47-workbuddy

- 消息转发列表默认折叠与不勾选：`gui/pages/message_forward.py` 改用 `▸ Album`、默认 `Unchecked`，新增 `_expand_all_groups` / `_collapse_all_groups` 与「全部展开 / 全部折叠」按钮。
- 扫描风控自动退避：`telegram/rate_limit.py` 的 `call_paced` 在限流等待后自动提高 `RequestPacer.interval`（最高 5 秒），连续 20 次成功后以 0.8 倍逐步恢复；`config/loader.py`、`resources/default_config.toml` 将 `history_scan_interval_seconds` 调为 0.5、`rate_limit_max_wait_seconds` 调为 1800。
- 转发数量与速度：`telegram/message_forward.py` 将 `MAX_BATCH_SIZE` 收紧为 50，新增 `forward_batches` 保证连续同 Album 整组同批；新增 `CUSTOM_PACING`、`is_copyable_content_type`；`gui/settings/forward_options_panel.py` 新增自定义每批条数与间隔控件，`gui/pages/message_forward.py` 接入自定义参数。
- 排除不可复制的服务/账单消息（含 `messageForumTopicCreated`），保证「普通转发（去引用）」输出与源消息分组、说明一致（副本不保留原作者/日期为 Telegram 接口限制）。
- 测试：更新 `tests/test_message_forward.py`、`tests/test_album_merge.py`，新增 `tests/test_scan_rate_limit_backoff.py`。
- `VERSION`、`sidebar.py`、`RELEASE_NOTES.md`、`gui/main_window.py`、`source-release/make_source_zip.py`：升级至 `2.5.47-workbuddy`。

## 2.5.46-workbuddy

- 撤销「组标题显示图片所在文件夹名」：`gui/settings/upload_panel.py` 移除 `folder_name_check` 及配置读写，`core/album.py` 移除 `caption_folder_names` 与 `include_folder_names` 参数，`config/loader.py` 移除 `CAPTION_INCLUDE_FOLDER_NAMES`，`gui/pages/upload.py`、`gui/dialogs/caption_dialog.py`、`upload/queue.py` 移除对应串联；删除 `tests/test_caption_folder_names.py`，`resources/default_config.toml` 删除 `include_folder_names`。
- `VERSION`、`sidebar.py`、`RELEASE_NOTES.md`、`gui/main_window.py`、`source-release/make_source_zip.py`：升级至 `2.5.46-workbuddy`。

## 2.5.45-workbuddy

- 取消上传限速：移除 `core/rate_limiter.py` 与 `tests/test_upload_rate_limit.py`，`gui/integration.py` 不再限流提交，`gui/settings/upload_panel.py` 移除限速控件，`config/loader.py` 移除 `UPLOAD_SPEED_LIMIT_KBPS` 及并发数/预上传联动；`resources/default_config.toml` 删除 `speed_limit_kbps`。
- 取消 4/9 宫格封面：`gui/settings/upload_panel.py` 仅保留「单帧截图」，`media/video_pipeline.py` 移除宫格采样与拼图生成，`config/loader.py` 对旧 `grid4`/`grid9` 配置回退 `single`，`resources/default_config.toml` 更新注释。
- 新增上传标题文件夹名：`core/album.py` 新增 `caption_folder_names` 与 `format_upload_caption(include_folder_names=...)`；`config/loader.py` 新增 `CAPTION_INCLUDE_FOLDER_NAMES`，`gui/settings/upload_panel.py` 新增 `folder_name_check`；`gui/pages/upload.py`、`gui/dialogs/caption_dialog.py`、`upload/queue.py` 接入该选项，保证预览/编辑/发送一致。
- 测试：新增 `tests/test_caption_folder_names.py`，更新 `tests/test_v1215_ui_and_toc_update.py`；回退撤销卡片队列后遗留的两处 QTreeWidget 断言（`test_audit_regressions.py`、`test_ui_refresh_regressions.py`）。
- `VERSION`、`sidebar.py`、`RELEASE_NOTES.md`、`gui/main_window.py`、`source-release/make_source_zip.py`：升级至 `2.5.45-workbuddy`。

## 2.5.44-workbuddy

- `telegram/media_download.py`：`resolve_destination` 在首选文件名被其他消息占用时，识别带 `_2`/`_3` 等冲突后缀且大小精确匹配的完整副本并返回 `already_complete=True`；`_download_one` 的已存在/缓存直复制快速路径补发 `state="done"` 进度并清理陈旧断点。
- `gui/pages/media_download.py`：`_file_status` 命中磁盘完整文件时清理对应陈旧断点（含大体积 `.part`），避免刷新后仍显示「暂停 99%」。
- `tests/test_media_download.py`：新增冲突后缀完整副本识别、快速路径上报完成与断点清理回归测试。
- `VERSION`、`sidebar.py`、`RELEASE_NOTES.md`、`gui/main_window.py`、`source-release/make_source_zip.py`：升级至 `2.5.44-workbuddy`。

## 2.5.40-workbuddy

- `gui/components/sidebar.py`：账号文字容器命名 `sidebarAccountColumn`，新增 `username_label` 并在 `set_login_status` 中显示 `@用户名`。
- `gui/theme.py`：新增 `QWidget#sidebarAccountColumn { background: transparent; }` 去除多余底色块，新增 `QLabel#sidebarAccountUsername` 样式。
- `tests/test_login_status.py`：补充用户名显示与透明容器样式断言。
- `VERSION`、`sidebar.py`、`RELEASE_NOTES.md`、`gui/main_window.py`、`source-release/make_source_zip.py`：升级至 `2.5.40-workbuddy`。

## 2.5.39-workbuddy

- `gui/pages/upload.py`：移除 `toggle_skip_button` 工具栏按钮、右键菜单「跳过此 Album / 恢复此 Album」及 `_update_edit_button` 中按钮状态同步；保留内部 `_toggle_album_skip` 兼容既有回归测试。
- `tests/test_upload_multi_file_selection.py`、`tests/test_audit_regressions.py`：改用「选择」列复选框触发整组跳过/恢复，并新增确认无旧按钮与右键菜单项的回归测试。
- `VERSION`、`sidebar.py`、`RELEASE_NOTES.md`、`gui/main_window.py`、`source-release/make_source_zip.py`：升级至 `2.5.39-workbuddy`。

## 2.5.38-workbuddy

- `gui/pages/upload.py`：新增 `_derive_skipped_albums` / `_normalize_skipped_selection`，以 `skipped_file_keys` 为唯一跳过事实来源，`skipped_album_keys` 统一由其派生并兼容旧缓存。
- `gui/pages/upload.py`：「跳过该组 / 恢复该组」按钮、右键菜单与 `_toggle_album_skip` 改为整组勾选/取消勾选；`_update_edit_button` 按派生状态展示文案；`_sync_checkbox_states` / `_apply_album_updates` 不再维护双轨跳过状态。
- `tests/test_upload_multi_file_selection.py`：新增 2 项冲突回归测试（全不选后按钮恢复、部分跳过与整组跳过兼容）。
- `VERSION`、`sidebar.py`、`RELEASE_NOTES.md`、`gui/main_window.py`、`source-release/make_source_zip.py`：升级至 `2.5.38-workbuddy`。

## 2.5.37-workbuddy

- `telegram/titles.py`：`TitleOptions` 新增 `keep_original_caption`，`format_title_caption` 按「新标题 → 原标题 → 文件名」顺序组合并做长度预算；`build_title_groups` / `new_title_groups` / `apply_title_edits` 透传原标题。
- `core/caption_style.py`：新增 `split_caption_blocks` 与 `middle_text` 参数，原标题段不加 Telegram 样式实体，前后两段仍按组标题/文件名样式渲染。
- `gui/settings/directory_title_panel.py`、`gui/pages/title_editor.py`、`gui/components/caption_styles.py`、`gui/main_window.py`：新增「保留原标题」选项、实时预览与标题列表样式渲染。
- `config/loader.py`、`media/video_pipeline.py`、`media/image_pipeline.py`、`media/mixed_pipeline.py`：新增按类型的 `caption_numbering_enabled` / `caption_prefix` / `caption_number_start`（图片沿用 `album_number_start`），默认关闭以保持原有日期/ Album 标签。
- `gui/settings/upload_panel.py`：视频/图片/混合上传参数新增标题编号行与组标题/文件名样式行，样式与 `[caption]` 共享并跨类型同步。
- `tests/test_caption_original_and_upload_numbering.py`：新增 9 项回归测试；`tests/test_settings_directory_title.py` 更新保留原标题断言。
- `VERSION`、`sidebar.py`、`RELEASE_NOTES.md`、`gui/main_window.py`、`source-release/make_source_zip.py`：升级至 `2.5.37-workbuddy`。

## 2.5.36-workbuddy

- `gui/pages/upload.py`：新增「选择文件」按钮与 `files_selected` 信号，支持 `QFileDialog.getOpenFileNames` 多选并计算共同父目录；扫描按钮在选中文件后切换为「扫描选中文件」，选择目录或手动编辑路径后恢复目录扫描。
- `gui/preview_tree.py`：新增第 5 列「选择」复选框（`CheckStateRole` / `setData` / `flags`），支持文件行、Album 行、分组行三态级联勾选；保持原有 0..3 列索引不变。
- `gui/pages/upload.py`：新增「全选」「全不选」按钮与文件级跳过集合 `skipped_file_keys`；统计、状态文案、懒加载文件行、整组跳过与任务同步均按文件级跳过计算，仅更新受影响分组。
- `gui/integration.py`、`gui/scanner.py`、`gui/main_window.py`：扫描链路透传 `selected_files`，在 Album 计划构建前按选中文件过滤 `ScanResult.items`。
- `upload/queue.py`：`UploadTask.from_preview` 支持 `skipped_file_keys` 过滤 pending_items 并按剩余文件重算标题。
- `tests/test_upload_multi_file_selection.py`：新增多选文件、扫描过滤、全选/全不选、单文件/整组级联勾选与入队排除回归测试。
- `VERSION`、`sidebar.py`、`RELEASE_NOTES.md`、`gui/main_window.py`、`source-release/make_source_zip.py`：升级至 `2.5.36-workbuddy`。

## 2.5.35-workbuddy

- `gui/pages/message_manager.py`、`gui/pages/title_editor.py`、`gui/pages/toc.py`：读取/提取按钮改用 `refresh` 图标，并在 `refresh_theme()` 中同步刷新。
- `gui/theme.py`：`primaryButton` 常态渐变改为 `accent → accent_fill`，与样例按钮的明亮蓝色渐变一致。
- `tests/test_message_manager.py`：新增读取按钮样式与图标一致性回归测试。

## 2.5.34-workbuddy

- `gui/pages/message_manager.py`：内嵌标题/目录页滚动内容上边距归零并统一为 `xl` 左右边距；操作记录工具栏加入 3 个 `MetricTile` 计数胶囊并在 `set_history_entries` 中实时更新。
- `gui/theme.py`：新增 `QSplitter#contentSplitter`、`QWidget#insetHost` 的 `bg_base` 内衬底色规则；`gui/pages/media_download.py`、`gui/pages/message_forward.py` 页面与页脚容器启用 `WA_StyledBackground`，消除原白色腰带。
- `gui/pages/toc.py`：工具栏改为 3 个计数胶囊在前 + 目录标题输入 + 提示；发送页脚状态行固定 32px 与其他页脚对齐。
- `gui/pages/media_download.py`、`gui/pages/message_forward.py`：工具栏新增 3 个 `MetricTile` 计数胶囊与静态提示；`step1_status` 移至页脚第二行（固定 32px），页脚高度与标题/目录页完全一致。
- `gui/pages/title_editor.py`：应用页脚改为操作行右对齐 + 固定 32px 状态行，与其他页脚一致。
- `tests/test_message_manager.py`：新增五标签卡片起点/宽度/页脚位置与高度/胶囊数量一致性回归；更新下载、转发页状态行断言。
- `VERSION`、`sidebar.py`、`RELEASE_NOTES.md`、`gui/main_window.py`、`source-release/make_source_zip.py`：升级至 `2.5.34-workbuddy`。

## 2.5.33-workbuddy

- `gui/pages/media_download.py`、`gui/pages/message_forward.py`：预览区 `list_host` 由裸 `QWidget` 改为与标题/目录页一致的 `Panel`（`surfaceCard`），工具栏与列表共用一张卡片，底部操作条左右边缘对齐。
- `gui/pages/message_manager.py`：操作记录区改为 `Panel` 卡片 + `EmptyState` 空状态（图标 + 标题 + 说明），`set_history_entries` 同步切换空状态/表格，工具栏按钮统一为 `compactButton`，主题刷新覆盖空状态图标。
- `tests/test_media_download.py`、`tests/test_message_forward.py`：更新断言为预览区属于 `Panel`；`tests/test_message_manager.py`：新增五标签卡片一致性回归测试。
- `VERSION`、`sidebar.py`、`RELEASE_NOTES.md`、`gui/main_window.py`、`source-release/make_source_zip.py`：升级至 `2.5.33-workbuddy`。

## 2.5.32-workbuddy

- `gui/pages/toc.py`：发送页脚改为 `QStackedWidget` 单行切换（发送新目录状态 / 更新 ID 输入 + 获取已有目录按钮 + 状态标签），固定高度，切换模式不再新增一行或改变布局高度；移除切换模式时自动发出 `fetch_existing_requested`，仅保留本地已记住 ID 的恢复；新增 `_send_status_label()` 将提示与进度按当前模式路由到可见标签；`set_busy` 区分 `fetch_existing` / `send` / `update` 文案。
- `gui/main_window.py`：`_toc_start` 区分「正在读取已有目录消息…」「正在更新目录消息…」，`_toc_completed` 在获取结果为空/选中后同步写入页脚状态提示。
- `tests/test_v1215_ui_and_toc_update.py`：新增模式切换高度不变、不自动联网获取、点击按钮才触发获取、状态路由的回归测试。
- `VERSION`、`sidebar.py`、`RELEASE_NOTES.md`、`gui/main_window.py`、`source-release/make_source_zip.py`：升级至 `2.5.32-workbuddy`。

## 2.5.31-workbuddy

- `gui/main_window.py`：`_download_failed`、`_forward_failed` 中误用 `self._source_error_message(...)` 改为模块级 `_source_error_message(...)`，避免来源聊天不可访问时失败处理自身抛 `AttributeError` 掩盖真实错误。
- `tests/test_source_selection.py`：新增失败处理器回归测试，覆盖下载与转发失败时的可操作提示文本。
- `VERSION`、`sidebar.py`、`RELEASE_NOTES.md`、`gui/main_window.py`、`source-release/make_source_zip.py`：版本号升级至 `2.5.31-workbuddy`，界面显示「WorkBuddy版 v2.5.31」。

## 2.5.30-workbuddy

- `telegram/session.py`：新增 `lease_active`、`account` 结构化账号信息（ID、昵称、用户名、头像文件 ID），`_read_account` 顺带读取 `getUser` 头像文件 ID；登出/授权失效时清空账号缓存。
- `gui/login_status.py`（新增）：`LoginStatusMonitor` 后台周期核验 `getAuthorizationState` / `getMe` / `getConnectionState`，识别未登录、授权失败、`406 AUTH_KEY_DUPLICATED` 与同步停滞（45 秒），下载并缓存 Telegram 头像；`_perform_relogin` 安全关闭会话并把旧授权数据库重命名为 `database_inactive_时间戳` 备份后触发交互登录。
- `gui/events.py`：`GuiConsoleUI.reset_stop()`，允许取消登录后重新开始验证。
- `gui/components/sidebar.py`、`gui/theme.py`：左下角状态框升级为账号卡片（头像、完整昵称、完整 ID、登录状态圆点、登录/重新登录按钮），保留 `set_connection_status` 兼容与折叠态显示。
- `gui/main_window.py`：接入登录状态监控与登录弹窗桥接，任务互斥检查、设置保存后刷新、退出前停止监控线程；状态栏同步显示授权冲突提示。
- `tests/test_login_status.py`（新增）：账号卡片、登录/重新登录动作、406 冲突识别、资料读取与授权库备份共 6 项测试。
- `VERSION`、`sidebar.py`、`RELEASE_NOTES.md`、`gui/main_window.py`：版本号升级至 `2.5.30-workbuddy`，界面显示「WorkBuddy版 v2.5.30」。

## 2.5.29-workbuddy

- `gui/pages/message_manager.py`：第 1 步来源行改为与底部转发目标行一致的紧凑样式，Chat ID 以 `· -100...` 直接显示在来源名称右侧同一行（完整 Chat ID / Topic ID 保留在 tooltip），移除单独占一行的 ID 文本，所有标签页共用；节省出的垂直空间给消息预览区。
- `gui/pages/message_forward.py`、`gui/main_window.py`：移除底部「快捷 ▾」按钮及「发送方式：」前缀，发送方式按钮直接显示当前方式（如「普通转发（含来源） ▾」），右下主按钮继续标明实际动作；清理无入口的「发回本来源」残留信号与方法。
- `tests/test_source_card.py`、`tests/test_message_manager.py`、`tests/test_message_forward.py`：同步紧凑来源 ID 与底部按钮断言，新增来源名与 ID 同行校验。
- `VERSION`、`sidebar.py`、`RELEASE_NOTES.md`、`gui/main_window.py`：版本号升级至 `2.5.29-workbuddy`，界面显示「WorkBuddy版 v2.5.29」。

## 2.5.28-workbuddy

- `gui/pages/message_forward.py`、`telegram/message_forward.py`：发送方式下拉改为三项：「普通转发（含来源）」「普通转发（去引用）」「合并转发」，并在主界面按钮上常驻显示当前发送方式（如「发送方式：普通转发（含来源） ▾」与主按钮「开始转发（含来源）」），避免选错。
- `gui/pages/message_forward.py`、`gui/settings/forward_options_panel.py`、`gui/main_window.py`：合并转发时在主界面直接显示「每条 N 条」下拉（2–10 个媒体），与「设置 → 转发」的每条消息媒体数量双向同步；设置页卡片改名为「合并转发」，字段名为「每条媒体数」。
- `gui/main_window.py`、`gui/pages/message_manager.py`：合并确认与结果弹窗统一使用「合并转发」并标注每条媒体数量。
- `tests/test_message_forward.py`：新增三种发送方式、主界面可见文案与每条数量同步回归测试。
- `VERSION`、`sidebar.py`、`RELEASE_NOTES.md`、`gui/main_window.py`：版本号升级至 `2.5.28-workbuddy`，界面显示「WorkBuddy版 v2.5.28」。

## 2.5.27-workbuddy

- 命名约定：由 WorkBuddy 制作/修改的版本统一称为「WorkBuddy版」，界面标题、变更记录与发布包同步使用 `WorkBuddy版 v2.5.27`。
- `gui/pages/message_forward.py`：重构转发页底部目标操作行，按「目标状态 → 目标设置 → 发送」三段排布。目标区显示规范名称与 Chat ID（话题 ID 在 tooltip 中可见），历史缓存标签自动去掉「· 最近目标」后缀并提示核对；「发回本来源 / 清除目标」收进「快捷 ▾」，「普通转发 / 合并为 Album 发送」收进「发送方式 ▾」，右下主按钮文案随发送方式变化，移除中间大段留白。
- `gui/main_window.py`：快捷设置为当前来源时保存干净标签，合并提示同步更新为新的按钮路径。
- `tests/test_message_forward.py`、`tests/test_album_merge.py`：新增目标行三段布局、快捷菜单、发送方式切换与历史标签清理回归测试。
- `VERSION`、`sidebar.py`、`RELEASE_NOTES.md`、`gui/main_window.py`：版本号升级至 `2.5.27-workbuddy`，界面显示「WorkBuddy版 v2.5.27」。

## 2.5.26-enhanced

- `telegram/album_merge.py`、`gui/pages/message_forward.py`、`gui/settings/forward_options_panel.py`、`gui/main_window.py`：消息转发页新增「合并为 Album 发送」，用 `inputFileId` 复用云端文件把勾选的单条照片/视频重发为真正相册（每批 2–10 条、说明策略可选、发送成功后删除原消息默认关闭），并支持「发回本频道」。
- `gui/pages/message_forward.py`、`telegram/message_forward.py`、`gui/main_window.py`：修复消息转发未检测受保护内容的问题。扫描来源时识别 `has_protected_content` 与单条消息保护标记，顶部显示与媒体下载一致的黄/绿状态胶囊，列表状态列标注「受保护」并给出具体 tooltip；失败原因明确提示受保护内容禁止转发/复制。
- `gui/dialogs/target_picker.py`、`telegram/targets.py`、`gui/main_window.py`：修复转发目标受来源类型限制的问题。转发目标选择器新增 `all` 模式，可自由选择频道、普通群组或群组话题，频道↔群组↔话题之间均可转发；上传目标逻辑保持不变。
- `gui/settings/upload_panel.py`、`gui/pages/upload.py`：修复上传页「参数方案」选择后弹回「当前自定义参数」且不生效的问题，旧方案中的退役字段不再影响匹配。
- `tests/test_album_merge.py`、`tests/test_message_forward.py`、`tests/test_telegram_targets.py`、`tests/test_upload_inline_options_and_preview.py`：新增相册合并、受保护提醒、混合目标选择与旧参数方案兼容回归测试。
- `VERSION`、`sidebar.py`、`RELEASE_NOTES.md`、`gui/main_window.py`：版本号升级至 `2.5.26-enhanced`，界面显示「增强版 v2.5.26」。

## 2.5.25-enhanced

- `telegram/media_download.py`：修复 TDLib 已把视频完整写入缓存（含 `_(0)` 等重名后缀）却仍被判「下载停滞失败」的问题。新增按精确大小与文件名模式定位 TDLib 最终文件的能力；当已收齐全部字节（`downloaded_size == expected_size`）时转入「等待最终文件落地」判定，不再重复触发停滞重建连接，并增加 120 秒收尾超时给出明确原因。
- `telegram/media_download.py`：停滞重建连接后同步 TDLib 新分配的 `file_id` 并注册到 `updateFile` 监听集合，避免继续轮询旧 ID 的陈旧状态；受保护内容缓存命中同样支持 TDLib 重名后缀。
- `tests/test_media_download.py`：新增重名后缀完整缓存复用、字节已收齐未标记 done 时正确收尾、停滞重建后新 file_id 同步三项回归测试；全量 685 passed / 1 skipped / 127 subtests。
- `VERSION`、`sidebar.py`、`RELEASE_NOTES.md`、`gui/main_window.py`：版本号升级至 `2.5.25-enhanced`，界面显示「增强版 v2.5.25」。

## 2.5.24-enhanced

- `telegram/media_download.py`：修复 TDLib 在代理下大文件下载中途卡死、重试无效的根因。检测到停滞时先 `cancelDownloadFile` 终止卡住的传输，再按真实 `downloadFile` 偏移重建连接，单次任务内最多自动重建 4 次并写入 `app.log`；异常重试前同样先取消旧请求。
- `telegram/media_download.py`：发起下载前用 `getFile` 与 `cache/temp` 实际字节数锚定断点，即使没有 checkpoint JSON（异常退出/重启）也能从已有临时文件续传；保存断点以临时文件实际字节为准（避免 TDLib 上报进度滞后导致几百 MB 进度丢失），断点写不成功时不再删除临时文件；停滞窗口收紧至 90 秒 / 512 KB，硬超时改为「持续有进展即顺延」，慢速大文件不再被 15 分钟一刀切杀掉。
- `tests/test_media_download.py`：新增停滞重建连接、无断点按 temp 续传、低速持续进展不误杀、断点按实际字节保存四项回归测试，更新既有请求顺序断言。
- `VERSION`、`sidebar.py`、`RELEASE_NOTES.md`、`gui/main_window.py`：版本号升级至 `2.5.24-enhanced`，界面显示「增强版 v2.5.24」。

## 2.5.23-enhanced

- `telegram/media_download.py`：逐文件下载失败现写入 `app.log`（含文件名、message_id/file_id、已下载字节与具体原因），不再静默失败；对 `connection lost`、超时、停滞等瞬时错误自动重试最多 3 次（3/8/20 秒退避），失败后保留 `.part` 断点；按 `downloadFile` 响应同步真实 `file_id` 并加入 `updateFile` 监听集合，解决 TDLib 重新分配 file_id 导致进度不更新与断点失效；断点主键改为 `message_id + expected_size`（兼容旧 `message_id + file_id`）；超时放宽至 15 分钟、停滞判定放宽至 3 分钟不足 1 MB。
- `gui/pages/media_download.py`：失败行「状态」列悬停显示具体错误原因；目标文件已完整存在时优先标「已下载」，不再被失败标记覆盖。
- `tests/test_media_download.py`：新增瞬时错误重试、重试耗尽保留断点、file_id 漂移、失败日志与状态 tooltip 测试，更新停滞用例断言。
- `VERSION`、`sidebar.py`、`RELEASE_NOTES.md`、`gui/main_window.py`：版本号升级至 `2.5.23-enhanced`，界面显示「增强版 v2.5.23」。

## 2.5.22-enhanced

- `gui/pages/media_download.py`、`gui/pages/message_forward.py`：移除第 2 步列表区多余的 `Panel` 包装，改为与标题/目录一致的「单层卡片 + 工具栏 + 主题树列表」结构，消除白卡套灰蓝卡的双层背景；为竖向 splitter 指定 `contentSplitter` 名称。
- `gui/theme.py`：`QSplitter#contentSplitter::handle` 默认透明、悬停才显示细线，保留拖动调高列表/底栏能力但不再出现粗灰分隔条。
- `tests/test_media_download.py`、`tests/test_message_forward.py`：更新无嵌套 Panel 与 splitter 对象名断言。
- `VERSION`、`sidebar.py`、`RELEASE_NOTES.md`、`gui/main_window.py`：版本号升级至 `2.5.22-enhanced`，界面显示「增强版 v2.5.22」。

## 2.5.21-enhanced

- `gui/pages/media_download.py`、`gui/pages/message_forward.py`：第 2 步工作区与底部操作栏统一改用与标题/目录一致的圆角 `Panel` 卡片与 `SPACE["xl"]` 左右留白，工具栏（状态文字 + 全选/全不选）位于卡片内顶部；底部卡片与工作区卡片左右对齐、统一为单行结构，转发页状态文字上移至工具行，保留 v2.5.18/19 已确认的保存目录/转发目标前置与绿/黄胶囊位置。
- `gui/pages/message_manager.py`：顶部扫描行状态文字对四个标签统一显示，下载中文案保持固定不跳动。
- `tests/test_media_download.py`、`tests/test_message_forward.py`：更新卡片结构、单行底部栏与状态文字位置断言。
- `VERSION`、`sidebar.py`、`RELEASE_NOTES.md`、`gui/main_window.py`：版本号升级至 `2.5.21-enhanced`，界面显示「增强版 v2.5.21」。

## 2.5.20-enhanced

- `gui/pages/media_download.py`：底部总进度条改为按本次任务全部所选文件字节数汇总的**单调整体进度**，不再随并发文件的上报交替回跳；速度改为总速度平滑 + 500ms 节流刷新；暂停/停止/完成与迟到队列信号不再残留旧速度或重新显示进度条。
- `gui/pages/media_download.py`：`reset_source_info()` 真正重置来源状态，隐藏绿/黄提示胶囊、恢复初始状态文案「选择来源与扫描范围后，读取媒体列表」，并清空底部进度/速度；胶囊仅在扫描成功后按真实保护状态显示。
- `tests/test_media_download.py`：更新重置断言，新增整体单调进度、速度节流与迟到信号过滤回归测试。
- `VERSION`、`sidebar.py`、`RELEASE_NOTES.md`、`gui/main_window.py`：版本号升级至 `2.5.20-enhanced`，界面显示「增强版 v2.5.20」。

## 2.5.19-enhanced

- `gui/pages/media_download.py`：状态提示移至列表上方选择行（`step1_status` 定宽省略显示），`protected_hint` 按来源保护状态显示绿色 `success` / 黄色 `warning` 胶囊及对应悬停说明；下载中 `set_worker_progress` 忽略常规进度文案以保持顶部提示固定，仅暂停/停止/失败/错误时切换；底部 `info_bar` 压缩为单行（44–56px），目录快捷控件、速度、总进度条与主按钮同排，`info_status` 保留为隐藏兼容控件。
- `tests/test_media_download.py`：更新胶囊颜色/文案、顶部状态行与单行底部栏断言，新增下载中提示固定回归测试。
- `VERSION`、`sidebar.py`、`RELEASE_NOTES.md`、`gui/main_window.py`：版本号升级至 `2.5.19-enhanced`，界面显示「增强版 v2.5.19」。

## 2.5.18-enhanced

- `gui/pages/media_download.py`：底部操作行在「开始下载」前增加保存目录快捷控件（目录名/选择目录/打开目录），新增 `pick_directory_requested`、`open_directory_requested` 信号；精简扫描计数与受保护重复提示。
- `gui/pages/message_forward.py`：底部操作行在「开始转发」前增加转发目标快捷控件（目标名/选择目标），新增 `pick_target_requested` 信号；精简常驻操作说明为计数。
- `gui/main_window.py`：连接下载/转发页快捷控件与设置面板、`_pick_forward_target` 等现有逻辑，实现双向同步；精简下载结果状态文案。
- `tests/test_media_download.py`、`tests/test_message_forward.py`、`tests/test_ui_refresh_regressions.py`：新增快捷控件位置与双向同步回归断言。
- `VERSION`、`sidebar.py`、`RELEASE_NOTES.md`、`gui/main_window.py`：版本号升级至 `2.5.18-enhanced`，界面显示「增强版 v2.5.18」。

## 2.5.17-enhanced

- `gui/pages/media_download.py`、`gui/pages/message_forward.py`：选择按钮（全选/全不选）移至列表右上独立工具行；下载页受保护提示胶囊同排左侧；底部信息栏改为两行结构，主按钮「开始下载/开始转发」独立一行右侧，与目录生成页「发送目录消息」按钮坐标对齐（y=736、右边缘 1243），状态/进度/速度移至最底一行；保留拆分器可调位置与高度。
- `tests/test_media_download.py`、`tests/test_message_forward.py`：更新主按钮/选择按钮位置回归断言，验证选择行在列表上方右对齐、主按钮在状态行上方且靠右。
- `VERSION`、`sidebar.py`、`RELEASE_NOTES.md`、`gui/main_window.py`：版本号升级至 `2.5.17-enhanced`，界面显示「增强版 v2.5.17」。

## 2.5.16-enhanced

- `gui/pages/toc.py`：去掉「发布方式」标签与隐藏控件占位，「发送新目录」下拉移至「发送目录消息」按钮前并与发送目标合并成一行；更新模式另展开 ID 行。
- `gui/pages/media_download.py`、`gui/pages/message_forward.py`：移除顶部操作面板，将受保护提示胶囊、全选/全不选与主操作按钮统一放置于底部整宽信息栏右下角，保留拆分器可调位置/高度。
- `telegram/message_forward.py`：新增 `FORWARD_PACING_PRESETS` 与 `ForwardOptions.pacing`；按节奏预设执行分批与间隔，命中 `FLOOD_WAIT` 自动退避并渐进恢复，批次失败自动拆单条重试。
- `gui/settings/forward_options_panel.py`、`gui/pages/message_forward.py`：设置 → 转发新增「转发节奏」下拉并持久化，`forward_options()` 读取该节奏预设。
- `tests/test_message_forward.py`、`tests/test_media_download.py`、`tests/test_directory_message.py`：新增底部操作栏、发布方式同行、节奏预设、限流退避与失败拆单重试回归断言。
- `VERSION`、`sidebar.py`、`RELEASE_NOTES.md`、`gui/main_window.py`：版本号升级至 `2.5.16-enhanced`，界面显示「增强版 v2.5.16」。

## 2.5.15-enhanced

- `gui/settings/download_options_panel.py`、`gui/settings/forward_options_panel.py`（新增）：分别承载原下载页「媒体文件与保存设置」与转发页「转发目标与方式」，均用 `QScrollArea` 防止撑破最小窗口。
- `gui/settings/directory_title_panel.py`、`gui/settings/__init__.py`、`gui/pages/settings.py`：设置左侧拆分为「目录 / 标题 / 下载 / 转发」独立栏目，`open_directory_title_settings(section)` 直达对应栏目。
- `gui/pages/media_download.py`、`gui/pages/message_forward.py`：移除顶部参数面板；7/6 列 `Interactive` 可调宽、根缩进 0、分组默认展开；下载页「开始下载 ⇄ 暂停」主按钮、右上角仅「停止」、底部整宽 `QSplitter` 信息栏与 `_init_column_widths()` 延迟初始化；受保护提示改为自适应宽度小胶囊并移入操作行，完整说明放在 tooltip。
- `gui/pages/message_manager.py`：参数设置按钮移至扫描按钮之后并按当前标签跳转对应设置栏目；移除右上角暂停键；Chat ID 布局保持原风格。
- `gui/glyphs.py`、`gui/theme.py`、`gui/main_window.py`：新增暂停图标与信息栏样式；连接下载/转发设置面板信号，减少底部状态栏跳动，扫描前清理陈旧 temp/checkpoint。
- `tests/test_media_download.py`、`tests/test_message_forward.py`、`tests/test_message_manager.py`、`tests/test_settings_directory_title.py`、`tests/test_scan_scope_and_compact_ui.py`、`tests/test_ui_refresh_regressions.py`：适配参数面板迁移并新增列宽、分组、受保护提示胶囊等回归断言。
- `VERSION`、`sidebar.py`、`RELEASE_NOTES.md`、`gui/main_window.py`：版本号升级至 `2.5.15-enhanced`，界面显示「增强版 v2.5.15」。

## 2.5.14-enhanced

- `gui/pages/media_download.py`：`set_busy` 不再禁用 `self.tree`，下载中列表保持启用；`set_item_progress` 为下载中状态设置主题强调色并在首次进度时滚动到活动行，暂停/完成后恢复；`_refresh_existing_status` 清除自定义前景色。
- `gui/pages/message_forward.py`：`set_busy` 不再禁用 `self.tree`，转发中列表保持可读。
- `tests/test_media_download.py`、`tests/test_message_forward.py`：新增下载/转发中列表保持启用与进度状态高亮回归断言。
- `VERSION`、`sidebar.py`、`RELEASE_NOTES.md`、`gui/main_window.py`：版本号升级至 `2.5.14-enhanced`，界面显示「增强版 v2.5.14」。

## 2.5.13-enhanced

- `gui/pages/message_manager.py`：`options_toggle`（参数设置）从 `source_row` 移到 `scan_row`（扫描按钮之后），并在下载/转发标签下显示；`_request_settings` 非标题标签统一跳转「目录与标题」目录卡片；`header.actions` 收纳下载页的「暂停」按钮并转发射 `download_pause_requested`。
- `telegram/media_download.py`：新增 `DownloadPaused`、`save_download_checkpoint` / `load_download_checkpoint` / `clear_download_checkpoint` / `prune_stale_checkpoints` / `_restore_resume_temp` / `_emit_item_progress`；`DownloadOptions` 增加 `resume_dir`；`_download_one` 支持暂停保存 `.part` 断点、以 `offset` 续传、逐文件下载百分比与 4 秒滑动窗口速度回调、续传失败自动回退全量；修正短停滞窗口下样本弹空导致不触发停滞的边界问题。
- `gui/download_worker.py`：新增 `item_progress`、`paused` 信号与 `pause_event` / `request_pause()`。
- `gui/pages/media_download.py`：新增「暂停」按钮与 `pause_requested` 信号；状态列按文件显示百分比、速度、暂停百分比、已下载、失败，组行同步汇总；`set_item_progress` / `set_paused`；`_file_status` 识别跨重启断点。
- `gui/main_window.py`：连接暂停信号、`item_progress` 与 `_download_paused`；扫描前清理过期断点；版本映射升级至 `2.5.13-enhanced`。
- `tests/test_media_download.py`、`tests/test_message_manager.py`、`tests/test_message_forward.py`、`tests/test_scan_scope_and_compact_ui.py`：新增暂停断点、offset 续传、续传失败回退、过期断点清理、逐文件进度/速度/暂停按钮与参数设置按钮位置回归测试。
- `VERSION`、`sidebar.py`、`RELEASE_NOTES.md`：版本号升级至 `2.5.13-enhanced`，界面显示「增强版 v2.5.13」。

## 2.5.12-enhanced

- `telegram/media_download.py`：新增 `cleanup_download_temp`、`prune_stale_temp_files`、`_size_matches` 与停滞窗口常量；`_download_one` 改为滑动窗口有效进展检测（2 分钟 / 2 MB）、显示单文件百分比、异常时取消并清理对应 temp；`_protected_cached_path` 收紧为精确 `local_path` 优先、`cache_dir` 内精确文件名、排除 `temp`、字节数严格相等、多候选取最新；导出清理函数。
- `gui/main_window.py`：下载扫描前清理陈旧 temp 并提示释放空间；`closeEvent` 补齐下载/转发 worker 的停止等待，`_download_release`/`_forward_release` 支持关闭续接，退出中抑制结果弹窗；`_cache_operation_allowed` 补齐下载/转发/标题/目录/来源核对互斥；版本映射升级至 `2.5.12-enhanced`。
- `tests/test_media_download.py`、`tests/test_gui_queue_theme.py`：新增停滞取消与 temp 清理、陈旧 temp 清理、受保护缓存排除 temp/大小不匹配、退出等待下载任务、缓存清理互斥共 5 项回归测试。
- `VERSION`、`sidebar.py`、`RELEASE_NOTES.md`：版本号升级至 `2.5.12-enhanced`，界面显示「增强版 v2.5.12」。

## 2.5.11-enhanced

- `telegram/media_download.py`：`_download_one` 在受保护来源下仅优先复用本地缓存，无缓存时回退正常 `downloadFile` 流程；新增 120 秒下载停滞检测与可操作错误提示；`_protected_cached_path` 增加 `telegram` 目录 sibling 缓存发现；进度文案统一。
- `gui/pages/media_download.py`：日期列前置（`_COL_DATE=1`）、日期格式改为 `YYYY-MM-DD`；受保护提示与按钮文案改为「优先复用本地缓存，无缓存时自动尝试正常下载」；`set_busy` 文案统一。
- `gui/dialogs/download_detail_dialog.py`：详情弹窗日期格式同步为 `YYYY-MM-DD`。
- `gui/main_window.py`：下载扫描进度与完成摘要文案同步更新；版本映射升级至 `2.5.11-enhanced`。
- `tests/test_media_download.py`：新增无缓存回退下载、回退失败提示测试；更新列顺序、日期格式与受保护提示断言。
- `VERSION`、`sidebar.py`、`RELEASE_NOTES.md`：版本号升级至 `2.5.11-enhanced`，界面显示「增强版 v2.5.11」。

## 2.5.10-enhanced

- `gui/pages/media_download.py`：列表列扩展为「选择 / 文件名 / 日期 / 标题名 / 类型 / 大小 / 状态」，列索引改用常量 `_COL_*`；文件行显示消息日期与 caption（tooltip 保留完整文本），Album 组行显示日期范围与组内首个非空标题；状态列刷新逻辑同步适配新列位置。
- `tests/test_media_download.py`：列索引改用常量，新增日期与标题名列回归测试。
- `VERSION`、`sidebar.py`、`main_window.py`、`RELEASE_NOTES.md`：版本号升级至 `2.5.10-enhanced`，界面显示「增强版 v2.5.10」。

## 2.5.9-enhanced

- `gui/pages/media_download.py`：新增 `_file_status()` / `_sync_group_status()` / `_refresh_existing_status()`，在 `set_items`、`set_source_info`、`set_directory`、目录/跳过选项切换及 `set_result` 时按目标路径与文件大小核对磁盘状态，已下载文件显示「已下载」而非「待下载」，组行汇总状态。
- `tests/test_media_download.py`：新增重扫后已下载状态、大小不符与选项切换回归测试。
- `VERSION`、`sidebar.py`、`main_window.py`、`RELEASE_NOTES.md`：版本号升级至 `2.5.9-enhanced`，界面显示「增强版 v2.5.9」。

## 2.5.8-enhanced

- `telegram/media_download.py`：`source_folder_name` 群名与话题名分隔符改为 `-`；新增 `download_target_directory()`，`resolve_destination()` 复用该纯逻辑。
- `gui/pages/media_download.py`：新增「打开目录」按钮与 `_open_directory()`（优先打开来源子目录，不存在则回退保存根目录）；复选框改名「按频道/群组名建子目录」并更新提示。
- `tests/test_media_download.py`：更新分隔符断言，新增目标目录计算与「打开目录」按钮回归测试。
- `VERSION`、`sidebar.py`、`main_window.py`、`RELEASE_NOTES.md`：版本号升级至 `2.5.8-enhanced`，界面显示「增强版 v2.5.8」。

## 2.5.7-enhanced

- `telegram/media_download.py`：新增 `is_protected_chat`、`source_folder_name`、`DownloadItem.local_path/local_done`、`DownloadOptions.source_label/protected_content/cache_dir`；受保护内容跳过 `downloadFile`/`getFile`，直接从本地缓存复制；子目录按来源命名。
- `gui/pages/media_download.py`：受保护提示条、「复制本地文件」按钮、「按来源建子目录」选项与 `set_source_info` / `reset_source_info`。
- `gui/main_window.py`：扫描前判定 `has_protected_content` 并生成来源目录名，传递到下载选项。
- `tests/test_media_download.py`：新增受保护判定、本地直复制、来源目录名与提示条回归测试。
- `VERSION`、`sidebar.py`、`main_window.py`、`RELEASE_NOTES.md`：版本号升级至 `2.5.7-enhanced`，界面显示「增强版 v2.5.7」。

## 2.5.6-enhanced

- `gui/pages/message_manager.py`：`_sync_shared_source()` 的 `previous` 优先取 `page.source_selected()`，避免选择新来源后共享下拉回退旧话题群，导致「媒体下载 / 消息转发」扫描仍用旧来源。
- `tests/test_message_manager.py`：新增普通群选择后共享来源与标题/目录/偏好同步回归。
- `VERSION`、`sidebar.py`、`main_window.py`、`RELEASE_NOTES.md`：版本号升级至 `2.5.6-enhanced`，界面显示「增强版 v2.5.6」。

## 2.5.5-enhanced

- `gui/pages/title_editor.py`：`_format_choice()` 对 `forum_topic_id == 0` 的普通群显示「群组」，仅话题来源显示「群组话题」。
- `gui/pages/toc.py`：「发送到来源频道/群组话题」改为「发送到来源频道/群组」。
- `tests/test_source_selection.py`：补普通群与话题群来源标签区分断言。
- `VERSION`、`sidebar.py`、`main_window.py`、`RELEASE_NOTES.md`：版本号升级至 `2.5.5-enhanced`，界面显示「增强版 v2.5.5」。

## 2.5.4-enhanced

- `gui/preferences.py`：`recent_targets` 加载、`remember_target()`、`save_shared_message_source()` 改用 `validate_source_target()`，允许普通超级群来源（话题 ID 0）持久化；上传/发送链路仍用 `validate_send_target()`。
- `gui/dialogs/target_dialog.py`、`gui/dialogs/target_picker.py`：上传目标模式的「最近目标」过滤普通群，核对期间禁用 `target_editor`。
- `gui/pages/toc.py`：普通群来源显示「群组」而非「群组话题」。
- `tests/test_source_selection.py`：补普通群来源记忆/重载与上传目标列表过滤回归。
- `VERSION`、`sidebar.py`、`main_window.py`、`RELEASE_NOTES.md`：版本号升级至 `2.5.4-enhanced`，界面显示「增强版 v2.5.4」。

## 2.5.3-enhanced

- `gui/dialogs/target_dialog.py`：`_save_source()` 改为通过 `TargetLookupWorker` 在后台线程执行 `verify_source()`；新增 `_source_verified()` / `_accept_source()` 与 `reject()` 取消支持；超时/网络/会话错误降级为缓存名称并直接确认，明确拒绝仍弹警告；最近目标列表与预览仅读缓存（`online=False`）。
- `gui/main_window.py`：`_resolve_source_label()` 仅读缓存名称，避免消息管理来源卡片在 Qt 主线程联网阻塞；窗口标题映射新增 `2.5.3-enhanced`。
- `tests/test_source_selection.py`：模拟耗时核对、超时降级与陈旧来源拒绝，验证点击「使用此来源」不阻塞 GUI 线程。
- `VERSION`、`sidebar.py`、`RELEASE_NOTES.md`：版本号升级至 `2.5.3-enhanced`，界面显示「增强版 v2.5.3」。

## 2.5.2-enhanced

- `core/identity.py`：新增 `validate_source_target()`，允许只读来源 `forum_topic` 模式 `forum_topic_id == 0`；上传目标仍用 `validate_send_target()` 保持话题 ID 必填。
- `telegram/targets.py`：`_choice()` 返回 `(chat_id, title, is_forum)`；新增 `chats_with_kind()` / `resolve_with_kind()`，`allow_plain_group=True` 时纳入普通超级群；`verify_source()` 改用 `validate_source_target`，`topic_id=0` 时跳过 `getForumTopic` 并拒绝未指定话题的论坛群。
- `gui/dialogs/target_picker.py`、`gui/dialogs/target_dialog.py`、`gui/components/telegram_target_editor.py`：来源模式开启 `allow_plain_group`，普通群列表项直接作为可选项，手动填写 ID 允许只填群 ID；发送目标选择器不变。
- `gui/source_names.py`、`gui/pages/message_manager.py`、`gui/dialogs/target_ui.py`：普通群不再因缺少话题名而反复在线查名，显示文案区分「群组」与「群组话题」。
- 测试：`tests/test_telegram_targets.py` 补普通群发现、核对、搜索框与手动填写 ID 回归。
- `VERSION`、`sidebar.py`、`main_window.py`：版本号升级至 `2.5.2-enhanced`，界面显示「增强版 v2.5.2」。

## 2.5.1-enhanced

- `telegram/targets.py`：新增 `TargetDirectory.resolve_topic()`，通过 `getChat` / `getSupergroup` / `getForumTopic` 精确核对 `chat_id:topic_id` 并返回 `(chat_id, chat_title, topic_id, topic_name)`。
- `gui/dialogs/target_picker.py`：`_search()` 识别搜索框中的 `-100...:话题ID` 并直接核对话题后选中；占位与无结果提示补充格式说明。
- `gui/components/telegram_target_editor.py`：`_normalize_pasted_ids()` 在校验或编辑结束时把粘贴到「群组 Chat ID」框的 `-100...:话题ID` 自动拆分到「话题 Topic ID」框。
- 测试：`tests/test_telegram_targets.py` 补 `resolve_topic` 精确核对与搜索框/手动填写 ID 话题输入回归测试。
- `VERSION`、`sidebar.py`、`main_window.py`：版本号升级至 `2.5.1-enhanced`，界面显示「增强版 v2.5.1」。

## 2.5.0-enhanced

- `gui/pages/media_download.py`：媒体列表按连续相同 `media_album_id` 分组为「Album N（X 个文件）」父节点 + 可勾选子文件，父项三态级联，双击展开并打开详情选择窗口；`selected_items()` 递归收集勾选文件并按消息 ID 排序，`set_result()` 同步失败/已下载/已跳过状态。
- 新增 `gui/dialogs/download_detail_dialog.py`：可滚动媒体组详情勾选弹窗（文件名、类型、大小、日期、消息 ID、Album ID、MIME、说明），固定底部全选/全不选/确定/取消按钮。
- `telegram/targets.py`：`TargetDirectory.chats()` 增加 `_public_chats()` 调用 TDLib `searchPublicChats` 补全公开目录搜索，与 `searchChatsOnServer` / `searchChats` 合并去重，精确 `@用户名` 优先；`loadChats` / `getChats` 与搜索 `limit` 提升到 100；公开目录 429 上抛、其他错误降级不影响常规搜索。
- 测试：`tests/test_media_download.py` 补 Album 分组、三态级联、双击详情与结果同步测试；`tests/test_telegram_targets.py` 补公开目录合并去重、精确用户名优先与公开搜索失败兜底测试。
- `VERSION`、`sidebar.py`、`main_window.py`：版本号升级至 `2.5.0-enhanced`，界面显示「增强版 v2.5」。

## 2.4.0-enhanced

- `telegram/media_download.py`：新增 `CONTENT_FILE_PATHS` 两层解析路径，`media_file_info()` 从 `messageVideo.video.video` 等嵌套结构读取真实 `file`，并从媒体描述符读取 `file_name` / `mime_type`；修复视频/动图/文件/音频/语音/圆形视频全部被漏掉的问题。
- `gui/pages/media_download.py`：图片等无原始文件名时显示 `fallback_filename()` 可读名称。
- `gui/pages/message_forward.py`：消息列表按连续相同 `media_album_id` 分组为「Album N（X 条）」父节点 + 可勾选子消息，父项三态级联，双击展开并打开详情选择窗口；`selected_items()` 递归收集已勾选项并按消息 ID 排序，`set_result()` 同步子行状态。
- 新增 `gui/dialogs/forward_detail_dialog.py`：可滚动消息组详情勾选弹窗（消息 ID / Album ID / 内容摘要 / 全文），固定底部全选/全不选/确定/取消按钮。
- 测试：修正 `tests/test_media_download.py` 视频夹具为真实 TDLib 嵌套结构并补 6 类媒体解析测试；`tests/test_message_forward.py` 补分组、三态级联、双击详情选择与结果同步测试。
- `VERSION`、`sidebar.py`、`main_window.py`：版本号升级至 `2.4.0-enhanced`，界面显示「增强版 v2.4」。

## 2.3.0-enhanced

- 新增 `telegram/message_forward.py`：`forward_items()` / `fetch_raw_messages()` / `forward_messages()`，Qt-free 后端，支持原样转发与作为副本发送（含去掉媒体说明）、分批 `forwardMessages`（TDLib 1.8.72 `topic_id` 话题对象）、逐条识别受保护消息、限流暂停续发与取消。
- 新增 `gui/pages/message_forward.py`、`gui/forward_worker.py`：目标选择、模式切换、消息列表、全选/全不选、进度与结果状态回写。
- `gui/pages/message_manager.py`：新增 `forward` 标签，共享来源与扫描范围，步骤 1 按钮改为「读取消息列表」，隐藏「参数设置」。
- `gui/main_window.py`：新增转发目标选择（不改写上传配置）、转发扫描/发送/停止/结果弹窗与任务互斥，登录认证桥接同时兼容下载与转发 Worker。
- `config/loader.py`、`resources/default_config.toml`、`data/config.toml`：新增 `[forward]` 段（`batch_size` / `interval_seconds`）。
- `gui/preferences.py`：新增 `forward_options` 持久化（模式、去说明、目标 JSON 与显示名）。
- `VERSION`、`sidebar.py`、`main_window.py`：版本号升级至 `2.3.0-enhanced`，界面显示「增强版 v2.3」。
- 测试：新增 `tests/test_message_forward.py`，更新 `tests/test_message_manager.py` 标签与紧凑标签栏断言。

## 2.2.0-enhanced

- 新增 `telegram/media_download.py`：`media_file_info()` / `download_items()` / `sanitize_filename()` / `fallback_filename()` / `resolve_destination()` / `fetch_raw_media_messages()` / `download_media()`，Qt-free 后端，支持 `updateFile` 回调与 `getFile` 轮询合并进度、受控并发、按条隔离失败、取消与限流重试。
- 新增 `gui/pages/media_download.py`、`gui/download_worker.py`：媒体类型筛选、目录与 Album 子目录、跳过已存在、全选/全不选、列表展示、进度与结果弹窗。
- `gui/pages/message_manager.py`：新增 `download` 标签与共享来源/扫描范围联动；该标签下提取按钮改为「读取媒体列表」，隐藏「参数设置」。
- `gui/main_window.py`：新增媒体下载任务调度、队列暂停/恢复、来源核对、取消与结果处理，并与其他 TDLib 任务互斥。
- `config/loader.py`、`resources/default_config.toml`、`data/config.toml`：新增 `[download]` 段（`max_concurrent` / `by_album` / `skip_existing`）。
- `gui/preferences.py`：新增 `download_options` 持久化。
- `VERSION`、`sidebar.py`、`main_window.py`：版本号升级至 `2.2.0-enhanced`，界面显示「增强版 v2.2」。
- 测试：新增 `tests/test_media_download.py`，更新 `tests/test_message_manager.py` 标签断言。

## 2.1.2-enhanced

- `gui/pages/message_manager.py`：`options_toggle` 文案由「选项…」改为「参数设置」，从扫描行移至来源行「选择来源…」右侧；tooltip 更新为「打开「设置 → 目录与标题」中的标题与目录默认参数」。
- `VERSION`、`sidebar.py`、`main_window.py`：版本号升级至 `2.1.2-enhanced`，界面显示「增强版 v2.1.2」。
- 测试：`tests/test_message_manager.py`、`tests/test_scan_scope_and_compact_ui.py` 更新按钮文案与同行对齐断言。

## 2.1.1-enhanced

- `gui/dialogs/target_dialog.py`：`source_mode` 下未连接 TDLib 时允许直接选择「最近目标」或手动来源（填充缓存名称），不再弹「无法核对来源」阻断窗口；已连接时仍在线 `verify_source()` 拦截失效来源；预览提示随连接状态切换。
- `VERSION`、`sidebar.py`、`main_window.py`：版本号升级至 `2.1.1-enhanced`，界面显示「增强版 v2.1.1」。
- 测试：`tests/test_source_selection.py` 新增离线选择回归测试。

## 2.1.0-enhanced

- 新增 `gui/source_names.py`：`resolve_source_names()` 在线读取并缓存 `chat_title` / `topic_name`（失效或离线时静默回退缓存），以及上传页风格的 `source_display_name()` / `source_display_ids()`。
- `gui/pages/message_manager.py`：第 1 步来源区移除可见下拉框与两个查找按钮，改为名称主行 + 小字 ID 行 + 单个「选择来源…」按钮；隐藏下拉仅作两页状态同步，新增 `pick_source_requested` 信号与名称解析回调。
- `gui/dialogs/target_dialog.py`：最近目标列表与预览名称调用 `resolve_source_names()` 在线补齐；错误提示改指「选择来源…」。
- `gui/main_window.py`：新增 `_resolve_source_label()` 与 `_pick_shared_source()`，连接就绪时自动刷新来源名称，来源选择统一复用上传式 `TargetDialog`。
- 测试：新增 `tests/test_source_card.py`（6 项）覆盖名称展示、在线解析与缓存、失效回退及来源卡片联动。

## 2.0.9-enhanced

- `telegram/targets.py`：新增 `TargetDirectory.ensure_chat()`（在 400/404 时通过 `createSupergroupChat` 实体化频道/群组）与 `verify_source()`（只读核对聊天类型与话题，不校验发送权限）。
- `gui/dialogs/target_dialog.py`：新增 `source_mode` / `initial_mode`，复用上传目标选择窗口作为来源选择器；确认时在线核对来源并写入名称与最近目标，不改写上传配置。
- `gui/main_window.py`：`_toc_pick_target(source)` 与 `_title_pick_source()` 改用上传式 `TargetDialog`；新增 `_prepare_history_source()` 在历史扫描前核对/实体化聊天，新增 `_source_error_message()` 为 `Chat not found` 给出可操作提示。
- `gui/pages/toc.py`、`gui/pages/title_editor.py`：按钮统一为「查找频道…」「查找群组和话题…」并补充与上传选择方式一致的提示。
- 测试：新增 `tests/test_source_selection.py` 覆盖聊天实体化、来源核对、上传式选择弹窗与错误提示。

## 2.0.8-enhanced

- `gui/main_window.py`：`_rate_limit_options()` 兼容 `config_service.get_config()` 返回的 `config.loader` 模块与测试用字典配置，修复扫描/读取媒体标题时的 `module 'tdlib_media_uploader.config.loader' has no attribute 'get'`。
- `tests/test_title_rate_limit_pacing.py`：新增 `RateLimitOptionsTests` 覆盖模块与映射两种配置形态及取值钳制。

## 2.0.7-enhanced

- 新增 `telegram/rate_limit.py`：`rate_limit_seconds` / `is_rate_limit_error` / `wait_for_rate_limit` / `RequestPacer` / `call_paced`，统一识别长 `FLOOD_WAIT` 与主动限速，支持取消与倒计时进度。
- `telegram/titles.py`：`classify_edit_error` 单列 `rate_limited`；`apply_title_edits`、`fetch_media_messages`、`extract_title_history` 支持 `edit_interval` / `scan_interval` / `max_rate_wait`，命中限流后暂停整批并从同一组续写，保留已成功结果；`summarize_edit_result` 标出限流失败组数。
- `telegram/toc.py`：`_request_with_retry`、`fetch_chat_history`、`extract_history_groups`、`fetch_existing_toc_messages` 统一走 `call_paced` 并支持扫描间隔与长限流等待。
- `resources/default_config.toml`、`data/config.toml`、`config/loader.py`：新增 `[tdlib].title_edit_interval_seconds`（0.6）、`history_scan_interval_seconds`（0.2）、`rate_limit_max_wait_seconds`（600）。
- 新增 `gui/dialogs/title_apply_result.py`：`TitleApplyResultDialog` 以摘要 + 可滚动明细 + 固定底部按钮取代超大 `QMessageBox`；`gui/pages/title_editor.py` 新增 `groups_for_results`；`gui/main_window.py` 接入配置 pacing 与「仅重试失败组」。
- 测试：新增 `tests/test_title_rate_limit_pacing.py` 覆盖限流识别、长等待续写、主动限速、超上限报告与弹窗限高/重试；全量测试 594 passed / 1 skipped / 120 subtests passed。

## 2.0.6-enhanced

- 移除「省略无意义文件名」：`telegram/titles.py` 删除 `is_noise_file_name`、`omit_noise` 字段与过滤；设置页、标题管理页、结果树与实时预览同步精简，旧配置值安全忽略。
- 新增 `core/caption_style.py`：样式规范化（`code` 互斥）、UTF-16 `textEntity` 生成、`formattedText` 组装与 Qt 富文本预览 HTML。
- 新增 `[caption].group_title_styles` / `filename_styles` 配置；移除只影响本地预览的 `[video].group_title_font` / `group_title_font_size` 及对应控件。
- 上传管线（video/image/mixed）与 `telegram/titles.py` 的 `edit_caption_query` / `apply_title_edits` 均写入样式实体；`gui/dialogs/caption_dialog.py`、`gui/pages/title_editor.py` 与 `gui/components/caption_styles.py` 按同样样式渲染预览。
- 测试：`tests/test_caption_styles.py` 覆盖 UTF-16 偏移、code 互斥、HTML 转义、配置读取、写回实体与两处界面联动预览；全量测试 584 passed / 1 skipped / 119 subtests passed。

## 2.0.5-enhanced

- `gui/settings/directory_title_panel.py`：将「视频标题默认选项」的 5 个平铺勾拆为「组标题（第一行）」「文件名列表（下面几行）」两个 `insetFrame`；「包含 Album 标题」改名「显示组标题」；新增 `_sync_title_enabled()` 父子联动置灰与 `_refresh_title_preview()` 实时预览（复用 `format_title_caption`）。
- `gui/pages/title_editor.py`：同步两块结构、总开关改名与父子联动置灰，新增 `options_preview_label` 实时预览；`_refresh_options_summary()` 统一刷新联动与预览。
- 底层 `TitleOptions` 字段与 `page_options["title"]` 存储结构不变，已有配置方案零迁移。
- 测试：`test_settings_directory_title.py` 新增 `test_title_options_grouped_into_heading_and_files_with_live_preview` 覆盖两处联动与预览。

## 2.0.4-enhanced

- `gui/settings/directory_title_panel.py`：移除 `toc_limit_combo`「提取条数」与 `title_limit_combo`「读取条数」，不再从设置页写回 `page_scan_scopes[page]["count"]`；扫描数量由消息管理页 `ScanScopeBar` 独占管理。
- `gui/settings/advanced_panel.py`：移除全局 `scan_stability_checks` / `scan_stability_interval`（运行时仅作本地/网络参数的 fallback），保留实际生效的本地与网络稳定检查设置。
- 测试：`test_settings_directory_title.py`、`test_message_manager.py`、`test_v1215_ui_and_toc_update.py` 同步移除已删除控件断言，并验证设置页保存不再改动扫描范围。

## 2.0.3-enhanced

- `gui/settings/upload_panel.py`：新增 `profiles_changed` 信号，在另存/删除参数方案后发出。
- `gui/pages/upload.py`：新增 `profile_applied` 信号；上传页显示时（`showEvent`）自动刷新「参数方案」列表，列表直接读取当前媒体类型的偏好方案；应用方案后发出提示信号。
- `gui/main_window.py`：将 `profiles_changed` 连接到三个上传页的方案列表刷新，`profile_applied` 连接到状态栏提示。
- 测试：新增 `test_saved_profile_refreshes_upload_combo_and_applies` 覆盖设置页另存后实时刷新与切换生效。

## 2.0.2-enhanced

- `gui/pages/upload.py`：移除「立刻上传」按钮与 `immediate_start_requested`；「上传参数」按钮恢复为触发 `edit_parameters_requested` 跳转设置页，移除页内可展开的 `options_drawer`，仅保留隐藏的 `options_panel` 供顶部「参数方案」下拉框便捷切换方案。
- `gui/queue_controller.py`：`enqueue()` 恢复原有无置顶入队行为。
- `gui/main_window.py`：恢复 `edit_parameters_requested` → `_open_upload_parameters` 连接，移除 `_start_upload_immediate()`；保留 `options_saved` 以支持参数方案切换写回配置。
- 测试：移除立刻上传相关用例，更新 `tests/test_upload_inline_options_and_preview.py` 覆盖参数跳转与便捷方案选择。

## 2.0.0-enhanced

- 界面风格恢复为 v1.2.26 原版：撤销迅雷 12 风格的石墨灰配色、双层图标轨侧栏与胶囊顶栏，恢复深蓝灰主题与单层分组侧栏；版本号与消息管理标签顺序保持不变。
- `gui/theme.py`、`gui/components/sidebar.py`、`gui/components/primitives.py`、`gui/main_window.py`：逐项还原 v1.2.26 视觉实现，仅保留 `2.0.0-enhanced` 版本显示映射。
- `gui/pages/message_manager.py`：消息管理「第 2 步」分段按钮顺序保持「视频标题管理 / 目录生成 / 操作记录」。
- 测试：移除 `tests/test_v20_xunlei_shell.py`，在 `tests/test_enhanced_ui.py` 中补充原配色与无图标轨/胶囊顶栏回归断言。

## 1.2.26-enhanced

- `gui/pages/settings.py`：恢复「设置 → 目录与标题」分类，嵌入 `DirectoryTitlePanel` 并完整展示目录消息与视频标题两组默认选项；新增 `open_directory_title_settings()` 支持按分组跳转；保存偏好后向主窗口发出 `ui_preferences` 变更通知。
- `gui/settings/directory_title_panel.py`：补回「提取条数」与「读取条数」两个选项（`PresetLimitCombo`，默认 300 条），保存时同步写入 `page_options` 与 `page_scan_scopes.count`，恢复默认规则时一并复位。
- `gui/pages/message_manager.py`：移除内置选项抽屉，保留扫描行「选项…」按钮与子页选项按钮，点击后直接跳转到「设置 → 目录与标题」对应卡片。
- `gui/main_window.py`：托盘/菜单与选项按钮统一跳转设置页；保存设置后刷新消息管理两页。
- `tests/`：更新设置页与消息管理跳转回归测试。

## 1.2.25-enhanced

- `gui/pages/task.py`：移除「当前传输」中的逐文件「文件进度」明细框，仅保留总进度条与速度/剩余/文件数/已传汇总信息，释放队列与 Album 明细区域。
- `gui/components/file_progress.py`、`gui/theme.py`：删除不再使用的文件明细进度组件与相关样式。
- `tests/`：更新传输进度回归测试，确认不再显示逐文件明细进度且最小窗口无滚动裁切。

## 1.2.24-enhanced

- `gui/settings/upload_panel.py`：上传参数分段按钮（视频/图片/混合）改为左对齐紧凑样式，与消息管理一致；「参数方案」行收紧为固定宽度，不再横贯整行。
- `gui/main_window.py`、`gui/tray.py`：悬浮窗改为独立顶层窗口，主窗口隐藏到托盘时不再连带隐藏；托盘「退出程序」延迟到菜单关闭后执行并显式退出应用，确保隐藏主窗口后也能真正退出。
- `gui/pages/title_editor.py`：移除「历史记录与回退」按钮（历史记录已在操作记录页）；扫描范围、读取按钮、状态与标题选项合并为一行。
- `gui/pages/message_manager.py`、`gui/pages/toc.py`：扫描范围、提取按钮、状态与选项合并为同一行，消除单独占行与大片留白。
- `tests/`：更新紧凑上传参数、托盘退出异步、悬浮窗独立性回归测试。

## 1.2.23-enhanced

- `gui/pages/upload.py`：参数方案控件移入第 1 步卡片标题行；`preview_stack` 改为弹性扩展并取消 340px 上限，与 `preview_container` 一同撑满滚动区剩余高度，移除 `layout.addStretch(1)`；空态与扫描结果统一居中。
- `gui/pages/message_manager.py`：分段选择条改为固定宽度按钮 + 左对齐；`action_card`、`content_stack` 与 `_CompactStack` 改为弹性扩展，移除 `root.addStretch(1)`；嵌入空态取消固定高度并垂直居中。
- `gui/pages/title_editor.py`、`gui/pages/toc.py`：取消 `entries_stack` 高度上限并改为较低最小高度，使预览列表与空态随窗口高度自适应填充。
- `gui/components/primitives.py`：`Panel.body` 在卡片内部布局中获得伸展因子，保证面板扩容时主体同步扩展。
- `tests/`：新增紧凑选择条与弹性预览区回归测试，更新上传预览高度断言；界面截图 `_ui_review/v1223_*.png`。

## 1.2.22-enhanced

- `gui/pages/upload.py`：移除常驻内联标题编辑区与 `preview_splitter`，预览树直接占满预览区；保留 `tree.doubleClicked` → `CaptionEditDialog`，工具栏/树提示注明「双击媒体组预览并编辑标题」。
- `gui/pages/title_editor.py`：隐藏常驻右侧编辑面板，新增 `titles_tree.itemDoubleClicked` → `TitlePreviewDialog`（单组当前/新标题预览、字数校验、恢复自动标题），保存后复用 `_caption_edited` 同步列表与勾选状态；列表启用隔行底色。
- `gui/pages/toc.py`：隐藏常驻右侧消息预览面板，新增「预览目录消息」按钮与 `entries_tree.itemDoubleClicked` → `TocPreviewDialog`；列表启用隔行底色并统一展开高度。
- `gui/dialogs/title_apply_dialog.py`、`gui/dialogs/toc_preview_dialog.py`、`gui/dialogs/caption_dialog.py`：新增 `TitlePreviewDialog` / `TocPreviewDialog`，统一弹窗主题间距、标签与按钮样式。
- `gui/theme.py`、`gui/pages/message_manager.py`、`gui/pages/*.py`：统一 `uploadTabButton` 中性选中态、按钮图标 12/13 px、选项/刷新按钮样式。
- `tests/`：新增双击预览回归测试，更新上传预览结构断言；界面截图 `_ui_review/v1222_*.png`。

## 1.2.21-enhanced

- `gui/pages/upload.py`：`preview_splitter` 由 `Horizontal` 改为 `Vertical` 单列（预览树在上、内联标题编辑在下），基础组标题与自定义追加同排，缩小按钮图标并收紧上传页头边距。
- `gui/pages/message_manager.py`：新增第三标签「操作记录」与紧凑表格（勾选 / 日期 / 原始标题 / 新标题 / 状态），复用 `TitleHistoryEntry` 展示与回退，`history_requested` / `revert_requested` 信号接入主窗口 `TitleHistoryStore` 与 `_title_revert`；分段标签改为纯文字并缩小按钮图标。
- `gui/components/history_table.py`、`gui/theme.py`：新增操作记录表格统一样式（浅灰表头、浅蓝选中/隔行、32px 行高、固定/拉伸列宽），收紧 `SPACE` 并缩小 `emptyIcon` 尺寸。
- `gui/components/primitives.py`：空状态图标盒 44→30 / 23→16，导航项图标 17→14。
- `gui/dialogs/title_history_dialog.py`：改用统一操作记录表格样式与「日期 / 原始标题 / 新标题」列序。
- `tests/`：新增操作记录表格与回退测试、上传预览单列断言，更新分段标签无图标断言；界面截图 `_ui_review/v1221_*.png`。

## 1.2.20-enhanced

- `gui/theme.py`、`gui/main_window.py`：新增 `install_wheel_guard`，全局忽略组合框与微调框的滚轮事件（事件继续向父滚动区传播），修复设置滚动时误改选项。
- `gui/pages/message_manager.py`：改为「第 1 步共享来源与扫描范围 + 第 2 步扫描后选择编辑标题/生成目录」结构；共享来源与扫描范围双向同步两子页；选项抽屉增加显式「收起」按钮并压缩高度；`_CompactStack` 控制最小窗口高度。
- `gui/pages/title_editor.py`、`gui/pages/toc.py`、`gui/preferences.py`：新增 `shared_message_source` 持久化与优先恢复，来源选择跨重启记忆；导出 `source_panel` / `preview_panel` 与 `busy_changed`；目录页新增「获取已有目录」按钮与自动触发信号；压缩目录空态高度。
- `telegram/toc.py`、`gui/dialogs/existing_toc_dialog.py`、`gui/main_window.py`：新增 `fetch_existing_toc_messages` 与「替换目录」勾选对话框，更新现有目录时自动获取候选消息 ID。
- `gui/pages/upload.py`：压缩第 1 步参数方案行（限宽 200px、Chat ID 合并、按钮同排）、统计条改紧凑芯片、预览空态限高、预览分栏与右侧标题编辑区限高并扩大最终预览占比。
- `tests/`：新增滚轮保护、来源记忆、已有目录获取、替换目录对话框与上传页紧凑布局测试，更新合并后默认标签断言。

## 1.2.19-enhanced

- `gui/pages/message_manager.py`：移除页头 `options_toggle`「默认选项」与 `open_options()` 无条件展开；由子页 `options_button` 触发 `toggle_options(tab)` 就地展开/收起共享抽屉，切页自动收起，修复无法折叠问题。
- `gui/pages/title_editor.py`、`gui/pages/toc.py`：选项按钮改为 checkable、带 `sliders` 图标与展开/收起提示，去除已失效的「设置 → 目录与标题」指引。
- `gui/components/sidebar.py`、`gui/pages/home.py`：「消息管理」图标由 `toc` 改为 `telegram` 纸飞机，与官方 Telegram 风格一致。
- `gui/pages/upload.py`：第 1 步新增「参数方案」直接下拉与可折叠「上传参数」内联抽屉（嵌入 `UploadPanel` 精简模式，含还原/保存选项）；第 2 步预览改为 `QSplitter` 左列表 + 右侧内联标题编辑（基础组标题/自定义追加/最终发送预览/恢复自动标题），提炼 `_commit_caption()` 与弹窗编辑共用；`refresh_config()` 同步应用视频组标题字体。
- `gui/settings/upload_panel.py`：新增 `set_inline_mode()` 与方案直接应用接口；视频 Album 分组卡片新增「组标题字体」下拉与「组标题字号」微调，读写 `video.group_title_font` / `video.group_title_font_size`。
- `gui/preview_tree.py`：`PreviewTreeModel.group_title_font` 支持视频组标题预览字体与字号；`config/loader.py`、`resources/default_config.toml` 新增对应配置项。
- `gui/main_window.py`：上传页传入 `preferences`；连接 `options_saved` → `_on_upload_options_saved()` 就地写配置并同步设置页；版本号更新为 1.2.19-enhanced。
- 测试：新增 `tests/test_upload_inline_options_and_preview.py`，更新消息管理折叠与侧边栏图标断言；界面截图 `_ui_review/v1219/`。

## 1.2.18-enhanced

- `gui/pages/message_manager.py` 改用 `PageHeader("工作区", "消息管理")` + `segmentedFrame` / `segmentedButton`（带图标、按主题切换图标色）+ `secondaryButton`「默认选项」；选项抽屉改用 `surfaceCard` 卡片样式；隐藏内嵌子页重复页头与 `StepPill`，将运行中的停止按钮提升到统一页头操作区。
- `gui/pages/title_editor.py`、`gui/pages/toc.py`：源面板与预览面板改为「第 1 步 · 选择来源与扫描范围」「第 2 步 · 核对并编辑标题 / 核对目录内容」；源面板新增缩进 `monoLabel` 显示 Chat ID / Topic ID；扫描栏与选项按钮之间加 stretch 避免扫描栏隐藏时按钮拉伸占满行；卡片间距与上传页一致；页头保存为 `self.header`。
- `gui/main_window.py`：`refresh_theme()` 纳入 `message_manager`；版本号更新为 1.2.18-enhanced。
- 界面截图核对：`_ui_review/message_manager_v1218/`。

## 1.2.17-enhanced

- 新增 `gui/pages/message_manager.py`：合并「视频标题编辑」与「目录生成」为统一工作台，顶部整行分段标签切换；内嵌「默认选项」抽屉，按当前标签通过 `DirectoryTitlePanel.set_section()` 只显示对应卡片，支持保存/还原并同步应用偏好；提示文字自动换行避免撑大最小窗口宽度。
- `gui/components/sidebar.py`、`gui/pages/home.py`：NAV 与首页快捷入口由 `toc`/`title` 合并为 `messages`「消息管理」；首页保留 `open_toc` / `open_title` 兼容信号并新增 `open_messages`。
- `gui/pages/settings.py`：移除「目录与标题」分类与 `directory_title_panel`，设置页仅保留 6 项；`gui/settings/directory_title_panel.py` 暴露卡片引用并新增 `set_section()`，隐藏重复说明行。
- `gui/main_window.py`：以 `MessageManagerPage` 替换原直接入栈的 `toc_page`/`title_page`，`_open_directory_title_settings()` 改为展开消息管理选项抽屉；设置保存时刷新消息管理抽屉；版本号更新为 1.2.17-enhanced。
- 测试：新增 `tests/test_message_manager.py`；同步更新目录消息、标题编辑、设置、v1.2.15 界面回归断言。

## 1.2.16-enhanced

- `gui/settings/directory_title_panel.py` 移除 `toc_limit_combo` / `title_limit_combo`（「提取条数」与「读取条数」），补充两条说明指向对应页面顶部扫描栏；`toc_payload` / `title_payload` 不再写入 `limit`，清理重复的 `_watch` 绑定。
- `gui/pages/toc.py`、`gui/pages/title_editor.py` 的扫描范围不再被设置页 `limit` 覆盖，完全由 `page_scan_scopes` 持久化；仅在无扫描范围记录时把旧 `limit` 迁移一次；`reset_title_options` 不再重置扫描范围。
- `gui/main_window.py` 从聊天历史提取目录时只传 `scope=page.scan_scope()`，去掉多余的 `limit` 参数；版本号更新为 1.2.16-enhanced。
- `tests/test_page_options.py`、`tests/test_settings_directory_title.py`、`tests/test_v1215_ui_and_toc_update.py` 同步更新断言并补充设置页保存不影响扫描范围、旧 `limit` 迁移的回归测试。

## 1.2.15-enhanced

- `gui/components/primitives.py` 新增自绘 `RoundedSpinBox`（无箭头、圆角边框主题自适应），`gui/settings/directory_title_panel.py`、`gui/pages/title_editor.py` 的「起始编号」改用该类，统一与前缀/读取条数输入框风格。
- `gui/floating_monitor.py` 移除 `pause_toggle_requested` 信号与右键「暂停/继续上传」动作，`gui/main_window.py`、`gui/settings/general_panel.py` 同步清理，`tests/test_enhanced_v129.py` 更新断言。
- `gui/settings/directory_title_panel.py`：加宽 `toc_mode_combo` / `toc_grouping_combo` / `toc_layout_combo` / `toc_time_combo` 消除文字遮挡；新增「怎么设置」说明行与每项 tooltip，解释提取条数、分组方式、条目内容与排版。
- 缩略图宫格：`config/loader.py` 与 `resources/default_config.toml` 新增 `VIDEO_THUMBNAIL_STYLE` / `MIXED_THUMBNAIL_STYLE`（`single` / `grid4` / `grid9`）；`media/video_pipeline.py` 新增 `THUMBNAIL_STYLES`、`_grid_sample_times`、`compose_thumbnail_grid` 并扩展 `build_thumbnail(style=...)`；`media/video_prepare.py`、`media/video_pipeline.input_video`、`media/mixed_pipeline.py` 传递样式参数；`gui/settings/upload_panel.py` 新增视频/混合「缩略图样式」下拉框。
- 更新现有目录：`telegram/toc.py` 新增 `parse_toc_message_ids`、`edit_toc_message_query`、`update_toc_document`（`editMessageText` 原地更新）；`gui/pages/toc.py` 新增「发布方式」与「现有目录消息 ID」输入，`gui/main_window.py` 按模式调用发送/更新并显示对应结果；`gui/preferences.py` 新增 `toc_update_ids` 持久化每个目标上次更新的消息 ID。
- 版本号更新为 1.2.15-enhanced；新增 `tests/test_v1215_ui_and_toc_update.py`（7 项测试）。

## 1.2.14-enhanced

- `gui/theme.py` 新增 `uploadTabBar` / `uploadTabButton` 整行分段标签样式（选中蓝色渐变）；`gui/settings/upload_panel.py` 改用整行等宽三栏，移除三个子面板内的嵌套 `QScrollArea`，共享准备队列/共用目录/限速改为紧凑横排，速度上限 spinbox 去掉箭头。
- `gui/floating_monitor.py` 移除 `pause_button` 与 `close_button`，只展示进度与网速；新增 `_build_context_menu()` 右键菜单（暂停/继续上传、显示主窗口、隐藏悬浮窗、退出程序）及 `show_main_requested` / `quit_requested` 信号；`gui/main_window.py` 连接对应处理；`gui/settings/general_panel.py` 更新提示文案。
- 版本号更新为 1.2.14-enhanced；`tests/test_enhanced_v129.py` 新增上传分栏与悬浮窗右键菜单测试（2 项）。

## 1.2.13-enhanced

- 新增 `gui/components/date_picker.py`：自绘日期选择器与主题日历弹窗（保留 `date()` / `setDate()` / `dateChanged` 接口），替换原生 `QDateEdit` 的 spinbox 箭头与系统日历风格。
- `gui/theme.py` 新增 `_date_picker` 样式段，浅/深主题统一输入框、下拉箭头、日历导航、日期格与月份菜单；`gui/assets.py` 新增日历左右箭头 SVG 资源。
- `gui/components/scan_scope.py` 加宽模式与单位下拉框至 136px，日期框按字体度量自适应；修正开始日期时间戳为当天 00:00:00（原先为 23:59:00）。
- 版本号更新为 1.2.13-enhanced；`tests/test_scan_scope_and_compact_ui.py` 新增控件宽度、日期边界与主题日历弹窗测试（8 项）。

## 1.2.12-enhanced

- 新增 `telegram/scan_scope.py` 与 `gui/components/scan_scope.py`：统一扫描范围（全部 / 按时间范围 / 最近 N 条消息或 N 组），持久化到 `UiPreferences.page_scan_scopes`，不改动原有 `page_options` 数据结构。
- `telegram/titles.fetch_media_messages` / `extract_title_history` 与 `telegram/toc.fetch_chat_history` / `extract_history_groups` 支持按时间窗口、按消息数、按组数及全部扫描；按组计数保持相册/日期分组完整。
- 目录消息与编辑标题页移除「第 N 步」标题行与大号统计卡片，页头新增零占高 `StepPill`，统计改为紧凑内联 `MetricTile(compact=True)`，空状态改为 64px 提示条。
- 目录与标题工作台取消纵向滚动，条目列表与预览/编辑改为左右 `QSplitter`，固定操作栏精简为单行；长说明放到工具提示。
- 版本号更新为 1.2.12-enhanced；新增 `tests/test_scan_scope_and_compact_ui.py`（7 项测试）。

## 1.2.11-enhanced

- 新增 `media/metadata.py`：按需调用内置 ExifTool 读取单个媒体文件的全部标签，提供常用信息摘要与 JSON/CSV/TXT 导出格式；ExifTool 路径支持配置值与内置目录回退发现。
- 新增 `gui/dialogs/metadata_dialog.py`：文件选择、标签读取、常用摘要、筛选表格、复制全部与 JSON/CSV 导出；首页快捷操作新增「媒体元数据」入口。
- 不改动扫描期 `-time:all` 元数据缓存及上传分组逻辑。
- 版本号更新为 1.2.11-enhanced；新增 `tests/test_media_metadata.py`（6 项测试）。

## 1.2.10-enhanced

- 新增平均上传限速：`config.toml` `[upload].speed_limit_kbps`（0 不限速）、`core/rate_limiter.UploadRateLimiter`、`gui/integration.TDLibSender` 提交前节奏控制；启用时限速自动将 `TDLIB_MAX_CONCURRENT_FILE_UPLOADS` 降为 1 并关闭预上传。
- 设置 → 上传参数新增「限制平均上传速度」开关、KiB/s 数值与常用预设。
- 修复托盘「退出程序」在「最小化到托盘」开启时只隐藏不退出的问题；悬浮窗首次显示定位到屏幕右下角，关闭按钮改为更清晰的「✕」。
- 版本号更新为 1.2.10-enhanced；新增 `tests/test_upload_rate_limit.py`（6 项测试）与托盘/悬浮窗回归测试。

## 1.2.9-enhanced

- 上传参数新增「图片 / 视频 / 混合共用一个本地目录」设置（`UiPreferences.shared_source_dir` / `shared_source_path`），开启后在任一上传页选择目录会同步写入三种媒体路径。
- 目录消息与编辑标题设置页新增「配置方案」（`UiPreferences.page_profiles`），支持另存、切换与删除命名方案。
- 标题编辑：写回改为预览并修改对话框（`TitleApplyDialog`）；`TitleOptions` 新增 `numbering_enabled` 与 `omit_noise`，自动省略剪贴板截图等无意义文件名；预览区改为左右分栏自适应高度；新增 `TitleHistoryStore` 本地写回历史与 `TitleHistoryDialog` 回退入口。
- 新增系统托盘（`TrayController`）与可拖动置顶悬浮窗（`FloatingMonitor`，显示进度百分比、网速与当前文件），设置 → 常规可开关并支持关闭时最小化到托盘。
- 版本号更新为 1.2.9-enhanced，窗口标题与侧栏显示「增强版 v1.2.9」；新增 `tests/test_enhanced_v129.py` 8 项测试。

## 1.2.8-enhanced

- 新增「设置 → 目录与标题」分类（`DirectoryTitlePanel`），参照「上传参数」集中管理并持久化目录消息（来源方式、分组方式、条目内容、排版、提取条数）与编辑标题（标题规则、标题编号、读取条数）默认选项；SettingsPage 保存后同步刷新两个工作台。
- 目录页与标题页第 1 步移除选项行，改为当前配置摘要 +「选项设置…」快捷入口；`PresetLimitCombo` 提供 50/100/200/300/500/1000/2000 下拉预设并支持自定义 20–2000 条，选择结果自动记住。
- 移除目录消息、编辑标题、媒体上传三个工作台顶部的 StepRail 显示（状态逻辑保留），腾出垂直空间；第 3 步固定操作栏保留。
- 新增 `tests/test_settings_directory_title.py`（3 项测试）；版本号更新为 1.2.8-enhanced，窗口标题与侧栏显示「增强版 v1.2.8」。

## 1.2.7-enhanced

- 「目录消息」第 3 步（发送目录消息、选频道 / 选超级群话题、目标勾选与状态）与「编辑标题」第 3 步（写回 Telegram 标题与说明）从滚动内容移入底部固定操作栏，与媒体上传页「加入上传队列」行为一致，无需再向下滚动。
- 页面统一为「固定步骤条 + 可滚动第 1/2 步 + 固定第 3 步操作卡」布局；新增回归测试 `test_toc_and_title_action_cards_are_pinned_outside_scroll`，原生渲染在浅色 / 深色主题与最小窗口尺寸下复核无遮挡。
- 版本号更新为 1.2.7-enhanced，窗口标题与侧栏显示「增强版 v1.2.7」。

## 1.2.6-enhanced

- 修复上传页步骤条文字遮挡：蓝色连接线原先与步骤标题处于同一水平位置，穿过「选择目录」文字；`StepRail` 改为双层布局（上排圆点 + 连接线，下排标题与说明），固定高度 86px。
- 抽离 `StepRail._layout` 统一计算圆点 / 标题 / 说明几何，新增回归测试 `test_step_rail_connector_never_crosses_text` 断言连接线始终在文字上方；原生渲染在 880–1536 宽与浅色 / 深色主题下复核无遮挡。
- 版本号更新为 1.2.6-enhanced，窗口标题与侧栏显示「增强版 v1.2.6」。

## 1.2.5-enhanced

- 修复查找频道有时找不到的问题：`TargetDirectory.chats` 合并 `searchChatsOnServer` 与本地 `searchChats` 结果；支持 `@用户名`、`t.me/用户名` 通过 `searchPublicChat` 查找，支持 `t.me/c/<id>/<message>` 链接换算 Chat ID；`_chat` 对 404 也尝试 `createSupergroupChat` 以便按完整负数 ID 定位未在本地列表的频道。
- `TargetPicker` 新增「手动填写 ID」按钮（目录消息、编辑标题与上传目标通用）：可输入负数 Chat ID、`@用户名`、`t.me` 链接；群组话题支持 `ChatID:TopicID` 或先解析群组再选话题；在线时核对真实标题与类型，离线时可直接填写负数 Chat ID。
- 新增 `TargetDirectory.resolve` 与 3 项回归测试；版本号更新为 1.2.5-enhanced，窗口标题与侧栏显示「增强版 v1.2.5」。

## 1.2.4-enhanced

- 修复目录消息发送成功却报“发送结果未确认”、拆分多页时每次只发出第一条的问题：TDLib `sendMessage` 返回的是临时消息编号，`updateMessageSendSucceeded` 确认的是服务器正式编号；`TDJsonClient.send_text_message` 现在直接返回确认结果中的正式消息编号（要求恰好一个有效编号），不再要求临时编号出现在确认列表中。
- 多页目录按顺序逐页发送并全部确认后返回；每条消息链接基于正式编号生成；确认编号数量异常仍按结果未知处理，保留防重复发送、拒绝 / 限流 / 取消逻辑。
- 新增回归测试模拟临时编号与正式编号不同的单条发送确认；版本号更新为 1.2.4-enhanced，窗口标题与侧栏显示「增强版 v1.2.4」。

## 1.2.3-enhanced

- 修复目录消息序号 101 之后的条目超链接丢失（只剩文字）：Telegram 每条消息只保留前 100 个文本实体，超出部分被静默丢弃；`_layout_pages` 现在同时按实体数分页（1 个加粗标题 + 每条标题 1 个超链接），达到 100 个实体前自动换页，每页最多 99 条带链接标题。
- 新增 `MAX_MESSAGE_ENTITIES = 100`；`validate_toc_content` 增加实体数量校验，超过 100 个直接抛错，避免静默截断。
- 无链接条目不计入实体预算；原有 4096 字符上限、跨页连续编号、四种目录排版与截断逻辑不变。
- 版本号更新为 1.2.3-enhanced，窗口标题与侧栏显示「增强版 v1.2.3」。

## 1.2.2-enhanced

- 目录消息新增「排版」选项：连续排列（省空间，默认）、每行 2 条、每行 3 条、每行 1 条（列表）；目录页第 1 步新增「排版」下拉，修改后预览与字符数实时更新并自动持久化。
- 默认排版由每行一条改为连续排列：条目间以「 ｜ 」分隔并在消息气泡内自动换行，目录标题行与正文间不再保留空行，显著减少占用行数与分页；切回「每行 1 条（列表）」时输出与旧版逐字节一致。
- 新增 LAYOUT_MODES / TocFormatOptions.layout 与规范化（非法值回退 flow）；各排版共用超链接实体、UTF-16 偏移、4096 字符分页与超长条目截断逻辑。
- 版本号更新为 1.2.2-enhanced，窗口标题与侧栏显示「增强版 v1.2.2」。

## 1.2.1-enhanced

- 目录消息新增「条目内容」格式选项：时间（日期 + 时间 / 仅日期 / 不显示时间）、数量、相册数、序号与「恢复默认」；预览与字符数实时更新，选项保存到 ui_preferences.json。
- 编辑标题新增「标题编号」选项：自定义标题前缀（默认 Album）与起始编号（1–9999），即时重算未手动修改的标题；新增「恢复默认规则」；选项同样持久化。
- 步骤条改为固定 64px 高并调整标题 / 说明行距与底部留白，避免短窗口或高缩放下说明文字被裁切；上传页步骤条显示更长目录名并提供完整路径悬停提示。
- 目录分组新增结构化条目信息（数量单位、相册数、时间文本），compose_toc 支持 TocFormatOptions 且默认输出与原格式完全一致。

## 1.2.0-enhanced

- 新增「编辑标题」功能：读取频道、超级群或群组话题里的媒体消息，按本频道/话题内从旧到新的顺序把每个媒体组编号为 Album 1、2、3…，提取视频/动图/文档/音频的文件名，图片等无文件名项使用「图片」等占位并占序号；支持包含 Album 标题、包含文件名、文件名显示序号三个与上传一致的可选项。
- 标题编辑页提供三步流程（选择来源 → 核对并编辑 → 写回 Telegram）：逐组预览当前/新标题与文件名、全选/全不选、单组手动改写与恢复自动标题、1024 字符计数与超限校验、受控停止。
- 在线写回使用 editMessageCaption 写入每组首条媒体消息，先经 getMessageProperties 检查可编辑性；标题未变化、不可编辑或编辑时限已过、消息已删除、无权限均自动跳过并分类汇总，超时给出核对提示，取消时保留已更新结果。
- 侧栏分组调整：「目录消息」与「编辑标题」移入「工作区」，「未确认上传」「历史记录」归入「核对与记录」；概览页快捷操作新增「编辑标题」。
- 修复小窗文字遮挡：状态栏「状态详情」按钮按字体宽度自适应；任务中心逐文件进度框固定为整行高度（短窗 1 行、常规 2 行，其余滚动），不再露出半行；880×580 下任务页与设置页不再整页出现纵向滚动条；目录/标题页条数微调框加宽；上传页搜索框占位文字缩短并增加提示。

## 1.1.0-enhanced

- 新增「目录消息」功能：从本地上传记录或 Telegram 聊天历史按相册 / 日期（天）/ 按月 / 来源目录 / 媒体类型分组，提取每组标题与消息链接，汇总为带文字超链接的目录消息并发送到频道、超级群或话题。
- 目录消息页支持逐条勾选、自定义标题、实时字符数与分页预览；超过 4096 字符时自动拆分为多条并跨页连续编号，单条超长标题自动截断并保留链接。
- 新增 TDLib 文本消息发送与送达确认，对无权限、话题/聊天不存在、结果未知、部分发送与取消分别给出明确提示并回显已确认链接。
- 目录消息的在线提取与发送期间自动暂停上传队列，结束后恢复；主窗口关闭或停止任务时安全收尾。

## 1.0.0-enhanced

- 整体视觉刷新：新石墨蓝配色、圆角加大（RADIUS xs 6 → 2xl 18）、按钮/卡片/输入统一到 34px 控件高度；统一页头新增栏目标签与两级标题层次。
- 侧栏收窄并强化当前页选中态（强调色底片、左侧指示条、加粗标题）；概览页重做状态卡、实时进度条与快捷操作行。
- 媒体上传页改为三步式流程（选择目录 → 扫描预览 → 确认入队），步骤条固定于顶部，底部确认栏常驻。
- 任务中心新增逐文件进度明细（文件名、已传字节/总大小、百分比、进度条），进度事件携带当前 Album 每个文件的实时进度。

## 2.1.3-ux.1

- 媒体上传页将「展开全部」「收起全部」合并到筛选工具栏，无预览项时禁用，释放列表纵向空间。
- 历史记录时间改为本地时区 `YYYY-MM-DD HH:MM` 显示并保留原始时间提示；说明列自适应窗口宽度；新增「仅已跳过」结果筛选。
- 未确认上传页在无记录时隐藏警告横幅；缩小列宽上限并在较窄宽度隐藏文件数列，避免横向滚动条。
- 设置页新增未保存更改提示、`Ctrl+S` 保存快捷键以及保存/恢复按钮说明提示。

## 2.1.3

- 在概览、侧栏和查找目标窗口显示当前 Telegram 账号的姓名和用户名。没有用户名时显示用户 ID。
- 视频、图片和混合模式可分别保存、切换、覆盖和删除多套上传参数方案。切换方案时沿用当前上传目标和共享准备队列设置。
- 图片支持按 EXIF 拍摄时间或文件修改时间升序、降序排列，可按天或按月分组。缺少拍摄时间时使用修改时间，预览中可查看日期来源。

## 2.1.2

- 统一上传目标选择界面，支持直接查找频道。重新选中相同目标时保留扫描结果。
- 修复 Windows 上封面和压缩图被临时占用时的写入冲突。
- 升级 tdjson 至 1.8.72，离线自检同时核对 Python 绑定与原生 TDLib 版本。
- 增加 Debian 12、13 的 amd64 安装包，沿用同一套桌面界面和上传流程。按 XDG 路径保存用户数据，识别 Linux 下的 SMB 和 NFS 挂载。
- 修复未安装可选 ExifTool 时无法保存其他高级设置的问题。Debian 可自动使用系统安装的 ExifTool。
- 验证目标时如修改标题或跳过分组，需重新确认清单。频道与群组查找区分本地筛选和在线查询。
- 收紧原件保护、断点及投递回执校验，批量核对恢复记录，目标不明的旧记录交由人工处理。
- 修正队列暂停、历史统计、目录校验、配置保存、ExifTool 重试以及暂存清理，限制媒体工具输出。

## 2.1.1

- 可以固定常用 Telegram 群组。下次打开目标选择窗口时，可从常用群组直接创建话题。创建成功后自动选中新话题。
- 视频、图片和混合模式的每组文件数支持直接输入 1–10，也可以用上下按钮调节。保存后重新扫描即可按新数量分组。
- 修复视频预检报错。超过 Telegram 大小限制的文件会单独记录并跳过，同组其余文件和后续组继续按顺序上传。

## 2.1.0

- 统一 Windows 和 macOS 的深浅色界面，重新组织概览、上传工作台、任务中心、历史记录和设置。
- 概览新增最近上传。折叠侧栏显示任务数量和提示，概览卡片支持键盘操作与可见焦点。
- 修复 Album 明细返回列表。上传预览会按尚未扫描、扫描中、取消、无结果、筛选无结果和读取失败分别显示状态。
- 未确认上传区分已读取的空记录、数量未知和读取失败。历史记录读取或写入遇到错误时保留原文件，并显示原因。
- 适配高 DPI 和较小的可用桌面。扫描与入队操作保持可达，长路径和报错可在状态详情中查看并复制。
- 修复 Windows 启动时副标题和空状态提示短暂作为独立窗口弹出的问题。

## 2.0.3

- 可在群组的话题列表中创建 Telegram 话题，并直接选为上传目标。
- 搜索话题时可以返回聊天列表，恢复此前的搜索结果和选中的群组。点击“全部聊天”可清除筛选并重新加载群组和频道。
- 修复部分确认的 Album 恢复时漏发其余文件的问题，并按原来源目录核对确认记录。
- 按聊天和临时消息 ID 关联 Telegram 回执，避免另一聊天的回执误确认当前文件。
- 修复同组同名视频并发转封装时输出串用、缓存清单遗漏及取消后仍发布输出的问题。
- 修复带透明色键的 PNG 没有按配置合成背景、卷根路径未识别暂存目录重叠，以及部分预检结果被误判为失败的问题。

## 2.0.2

- 在“修改目标”中登录 Telegram 并搜索群组、频道或群内话题。支持话题翻页、最近目标和手动填写 ID。
- 上传页、入队确认和任务详情同时显示已识别的目标名称与 ID。每项任务沿用入队时的 Chat ID 和话题 ID。
- 已连接时在入队前检查目标与本批媒体权限。离线时可先入队，显示“等待验证”。
- 开始准备媒体前重新检查任务的原目标及待上传图片、视频的发送权限。话题的关闭状态仅用于提示。
- 将 Telegram 原生绑定升级至 `tdjson 1.8.71.post1`。
- 修复仅重试失败文件时异常退出后的队列恢复，保留尚未送达的文件。
- 修复带上标数字的媒体路径排序，以及子进程输出在 UTF-8 字符中间结束时的解码。

## 2.0.1

- 统一标题编辑、预览与入队文本。附加的文件名只来自待上传成员。
- 断点重置按媒体类型、来源目录和 Telegram 目标限定范围，确认框显示断点条数。
- 大目录预览按需加载文件行，搜索覆盖尚未展开的媒体组。
- 队列分开保存文件清单、任务状态和顺序。暂停和排序只更新队列记录，旧队列自动迁移。
- 精简预取调度、相册确认结算和三种媒体的结果处理。诊断与上传统一使用同一套 FFmpeg 查找规则。
- Windows 版 FFmpeg 和 FFprobe 共用 LGPL 动态库，缩小便携 ZIP。

## 2.0.0

- 统一视频、图片和混合上传工作台，改进任务中心、历史记录、未确认上传和深浅主题。大目录支持搜索、筛选和局部界面更新。
- 任务中心顶部常驻上传进度条，下方左侧为队列，右侧可切换 Album 列表和日志，点击 Album 可查看文件和处理原因。移除拖动分隔条，列表、日志与标签页沿用应用主题边框，窄窗口下保留核心状态和待核对入口。
- 每个 Album 结算后立即更新任务中心的状态行和文件明细，避免下一组开始时前一组仍显示上传中。
- 任务可以按发送阶段重试整个 Album 或仅重试明确失败的文件。恢复和人工对账继续校验源文件快照、目标和本地断点，部分成功及未知结果保留保护。
- 并行预检、媒体构建和有界预取缩短发送间歇。队列任务共用 TDLib 会话，支持可取消的 FloodWait 等待、发送间隔及错误策略。
- 使用 SQLite WAL 保存断点、队列、未确认记录和元数据缓存，自动导入 V1.9 JSON 并保留原文件。增加媒体缓存容量设置与任务结束后的裁剪。
- 升级到 `tdjson 1.8.71`，提供默认关闭的远程预上传。持续没有字节进展或文件引用被明确拒绝时，可以安全回退到直传。
- 恢复仓库离线回归测试，在 Windows x64 和 macOS arm64 构建前执行完整回归，随包校验图标、许可、内置媒体工具及 `--self-test`。

## 1.9.7

- 修复 Windows 打包时 FFmpeg 下载链接过期。改用固定的月末 LGPL 构建，下载和缓存均保留 SHA-256 校验。
- 视频、图片和混合上传统一进入持久化队列，支持排序、暂停、续跑及异常退出后的安全核对。
- 上传过程中可并发扫描和编辑新草稿。任务以入队时的 Album、Caption 和媒体配置为准，发送前重新核对源文件和断点。
- 新增可配置的 Album 自动重试。开启后，明确的请求级限流拒绝与整组消息的可重试失败共用发送预算，按 Telegram 等待时间和配置间隔中的较大值等待。
- 队列核心拦截待核对任务。人工核对保留成功文件的断点，恢复时只上传剩余媒体。失败和中断任务可按原队列位置重新验证并恢复，也可确认跳过，历史记录会区分跳过与完成。
- 跳过失败或中断的任务前，核对清单、Telegram 目标、未确认记录和已发送文件的断点。源目录离线时仍可检查断点。缺失或损坏的断点会阻止跳过。
- 恢复、跳过和核对的检查与原子保存移到后台。任务中心显示实际检查进度。支持取消检查，并在安全结束后关闭窗口。
- 深色与浅色偏好即时保存，启动时先恢复主题再创建界面。

## 1.9.6

- 升级 TDLib/tdjson 至 1.8.69，适配新版照片、视频和混合 Album 请求结构。同步升级 Qt 6.12、FFmpeg 9.0.2、Pillow、imageio-ffmpeg、PyInstaller 和 GitHub Actions。
- 未确认上传简化为整组标记已发送或允许重新上传，保留已确认成功文件的断点和旧记录兼容。明确限流后按 Telegram 给出的时间重试一次，等待可取消。
- 修复发送确认到达时的误报超时、扫描取消和诊断信息丢失、断点目录覆盖泄漏、配置行尾注释丢失及 Qt 6.12 数字输入显示。
- 增加一次性重置所选媒体类型断点的入口。该操作保留其他类型的断点和未确认上传。
- 统一 GUI 扫描与预览入口，移除失效的兼容层和仓库内测试套件。自然排序每项只计算一次相对路径。
- 改用受支持的 macOS 15 arm64 构建环境，并修复动态媒体模块漏打包和 DMG 挂载偶发失败。两平台继续执行发布包自检与产物校验。
- 修复照片容器被误判为视频；视频与混合扫描在取消后停止后续文件头读取，超限原生视频不再生成无用缩略图。
- 视频按实际容器和编码判断：识别扩展名不符的视频文件；非原生容器和非 H.264/H.265 的 MP4 尝试无损流复制到 MP4，保留原编码并验证输出；转封装后再检查视频大小限制。
- 修复整组准备及发送前源文件变化漏检，处理副本绑定转换前快照；变化时延期并要求重新扫描。
- 消息确认按原发送顺序保存最终 ID；关闭时等待 TDLib 的最终 Closed 状态，阻止未关闭客户端重叠运行。
- 修复透明小图忽略背景色；预览共享标题缓存，图片按 Album 批量预检并复用有界元数据缓存。
- 上传断点保留原有 JSON 格式，整批原子保存成功后才更新内存完成状态；保存或重置失败时保留原记录。
- 缓存清理移到可取消的后台线程；进程输出上限改为持续排空的有界字节缓冲。
- 统一旧排序、有界调度和兼容调用；拆分准备快照与发送结果服务，运行配置使用只读快照。
- 复用锁定依赖下载与经过验证的 macOS FFmpeg 工具缓存。

## 1.9.5

- 整合 PR #18、#19、#20：发送当前 Album 时后台准备下一组，严格只提前一组；改善取消响应和扫描进度刷新。
- 扩展视频格式：MP4/MOV/M4V 使用原路径；编码兼容的 MKV/AVI/TS/MTS/M2TS 无损封装为 MP4，不重新编码视频或音频。
- 处理后的视频保留原文件名 stem，冲突时追加原扩展名或序号；跨平台忽略大小写，并保护 manifest 缺失时已有的文件、隐藏文件、包含 `.tmp.` 的文件及目录。
- 已确认并保存断点的组立即清理处理后的视频；失败或未确认时保留可复用文件。大小限制按实际待上传文件及账号 Premium 状态检查。
- 扩展静态图片输入至 WebP/BMP/TIFF，自动规范化尺寸、大小、EXIF 方向、透明背景和极端长宽比；动画或损坏文件跳过，原文件不修改，不降级为 Document。
- 优化图片探测，移除只为读取尺寸而创建的整图副本；规范化复用已读取的信息。复用图片缓存前验证完整解码、格式和尺寸，损坏缓存自动重建，并补齐取消检查。
- 修复旧说明中安全停止的描述；既有配置不自动迁移，新增扩展名需要用户手动补充。
- 发布构建使用合成 H.264/AAC 样本执行真实 FFmpeg/FFprobe 回归，验证五种待封装格式和三种原生格式，无需 H.264 编码器，也不模拟输出探测。

## 1.9.4

- 收窄媒体扫描入口：视频仅扫描 `.mp4`（不拦截 MP4 容器中的 H.265/HEVC），图片仅扫描 `.jpg`、`.jpeg`、`.png`；旧配置中的可能被 Telegram 按文件发送的容器和图片格式会被加载时过滤。
- 新增视频缩略图截图时间配置：视频和混合上传均支持 0.01 秒精度，并可在设置中分别调整；修改截图时间后，已有封面缓存需要通过“仅清理视频封面”手动清理。
- 上传使用已确认的预览快照和独立配置；扫描后新增文件不会自动加入，变化的文件会在发送前被拦截。
- 修复内联设置绕过任务锁、旧面板覆盖外部修改以及上传目标被运行中配置改变的问题。配置入口双向刷新：合并未冲突的待保存编辑；同一字段冲突时阻止静默覆盖并提示恢复或重新编辑。
- 未确认上传按文件快照保护，重新分组也不会绕过；TDLib 接收后立即保存消息 ID，保留部分成功和未知结果。
- 手动恢复使用原来源目录且不重置已有断点；旧记录缺少目录时要求明确选择，写入失败继续保留保护记录。
- 修复登录等待超时、暂存清理误删用户文件、损坏标题文件被覆盖，以及关闭窗口时缓存统计线程未停止的问题。
- 上传进度初始化改为线性计算；测试按功能拆分，移除重复的历史迁移索引。
- 发布只由版本标签触发，禁止覆盖已有 Release；固定 Actions 版本，统一资产名称与校验清单中的文件名。

## 1.9.3

### 正式版发布

- 合并 `1.9.3-beta1` 至 `1.9.3-beta5` 的全部功能、稳定性修复和跨平台构建成果。
- 修复任务中心深色模式下“当前 Album 包含的文件”列表（`QListWidget`）隔行背景颜色错位与文字对比度问题。
- 在媒体上传各路由（视频、图片、混合）添加“编辑上传参数”快捷按钮，一键直达设置中心对应分卷与高级配置面板，并受配置锁安全保护。
- 优化扫描预览工具栏：移除纯文本双击提示，恢复规范的“编辑标题”操作按钮（带矢量图标与工具提示），完整保留按钮、双击及右键上下文菜单三种交互途径。
- 修复 legacy 扫描器的 Album key、扫描快照、分组配置和上传页数据契约问题，统一 fallback 预览与实际上传规划。
- 修复上传验证开关、FFmpeg 压缩超时配置不生效，以及空白/示例 API Hash 未被拦截的问题。
- 修复扫描后文件大小显示漂移、配置错误状态不刷新和历史记录直接覆盖写入风险。
- 正式版最终审计与 UI 修正新增回归覆盖，完整离线测试集扩展至 326 项并全部通过。

## 1.9.3-beta5

### Settings 全内联化架构与配置入口重构

- **彻底内联化 6 大设置面板**：彻底废除“打开配置编辑器”、“打开扫描工具”等二级弹窗，左侧子导航重构为 6 项核心分类：`常规`、`Telegram`、`上传参数`、`高级选项`、`存储与缓存`、`环境与许可`；点击左侧直接在右侧内联展示表单与卡片。
- **就地修改与平滑持久化机制**：进入面板展示当前配置真实值，修改任意字段自动触发 dirty 脏状态检测；底部常驻操作区 `[恢复]` 与 `[保存更改]`，未修改时禁用、修改后高亮激活；点击恢复还原已保存值，点击保存就地校验并写回 `config.toml`，右下角提示“✓ 设置已保存”，无冗余弹窗阻断。
- **模块化 Settings 架构解耦**：创建专职 `gui/settings/` 子包（`base.py`, `general_panel.py`, `telegram_panel.py`, `upload_panel.py`, `advanced_panel.py`, `storage_panel.py`, `environment_license_panel.py`），消除巨石代码。
- **敏感字段安全掩码与可视化切换**：Telegram API Hash、代理认证密码与 MTProto Secret 默认使用密码掩码呈现；右侧提供切换显示/隐藏按钮（配 `eye` / `eye-off` 矢量图标），兼顾隐私安全与录入核对便利。
- **上传参数分段控制器与可复用目标编辑器**：顶部提供 Segmented Switcher（`[ 视频 ]` `[ 图片 ]` `[ 混合 ]`）无缝切换三类媒体的分组与相册参数；抽离可复用组件 `TelegramTargetEditor`，确保上传参数与修改目标弹窗数据流及校验完全一致。
- **高级选项卡片折叠与 NoButtons 无箭头微调框**：外部工具路径与 I/O 并发常驻展示；文件稳定性、外部进程超时、重试与批处理大小收纳为可折叠卡片，防界面过载；所有 SpinBox 统一采用现代无箭头设计。
- **环境诊断与开源许可融合**：合并原“环境诊断”与“关于与许可”为单一“环境与许可”面板；上半部网格化呈现 6 项核心依赖检测状态药丸，下半部集成软件信息、GPL-3.0-only 协议声明、可点击的 GitHub 项目主页链接与 `[在 GitHub 中打开]` 快捷按钮。

### Upload 交互精简与标题编辑去重

- **操作按钮文案优化**：顶部操作栏按钮移除多余省略号，精简为 `选择目录` 与 `修改目标`。
- **轻量目标编辑弹窗（TargetDialog）**：Upload 页面的“修改目标”只编辑目标 Chat ID、频道与话题 ID，不再堆叠排序、相册大小与文件名格式等全局设置，职责纯粹。
- **Caption 编辑去重与体验提升**：移除预览工具栏冗余的“编辑媒体组标题…”按钮，添加“双击媒体组可编辑标题”引导提示；双击或右键媒体组根节点直接调起专业 `CaptionEditDialog`；彻底删除 `upload.py` 中重复手写的内联简陋对话框逻辑。
- **Sidebar 品牌区精简**：移除侧边栏顶部品牌区重复的 Beta 版本 badge，左上角回归 App 标题与主题切换按钮；版本号收敛至侧边栏底部（`Version 1.9.3-beta5`）。
- **SVG 矢量图标库扩展**：新增 `github`, `sliders`, `eye`, `eye-off`, `external_link` 等纯代码矢量图标。
- **全量自动化测试扩充**：新增 `tests/test_beta5_settings_and_ux.py`，全套测试集扩展至 316 项并通过 100% 验证。

## 1.9.3-beta4

### GUI 第二轮深度重构与全面视觉现代化

- **扁平化 6 路由侧边栏与媒体上传枢纽（UploadHubPage）**：将视频、图片、混合上传整合至统一的“媒体上传”工作台，通过顶部现代分段控制器（Segmented Control）流畅切换；侧边栏收敛为“概览、媒体上传、任务中心、未确认上传、历史记录、设置与诊断”6 个清晰的核心路由。
- **原生 SVG 矢量图标系统与 High-DPI / Retina 多倍率渲染**：全面移除传统 emoji 图标，引入轻量纯代码 SVG 矢量图标渲染引擎；支持根据屏幕 `devicePixelRatio` 动态生成 1x/2x/3x 高清位图，选中状态与激活态自适应切换纯白（`#ffffff`）高亮。
- **二级设置导航与模块化分类**：设置中心全面重构为双级导航架构（常规、Telegram、上传参数、扫描与工具、存储与缓存、环境诊断、关于与许可），消除臃肿单一视窗；存储与缓存面板支持全量缓存与封面缓存细粒度维护。
- **全页面主题热刷新广播（refresh_theme）**：统一广播至主导航侧栏、首页看板、上传枢纽、视频/图片/混合上传页、任务中心、未确认上传对账中心、历史中心与设置页面，所有语义前景文本与自适应辅助按钮图标联动热重载。
- **浅色模式高对比度与选中文本修复**：新增 `text_selection` 设计令牌（浅色 `#0369a1`、深色 `#f8fafc`）并优化选区背景色，彻底解决浅色模式下多行输入框、下拉框、数据表格及扫描预览树在文本选中高亮时的反白不可读问题。
- **对话框现代去工具化与 860x560 紧凑可用性**：重构 `TargetDialog` 消除双层嵌套 GroupBox，全量数值微调框统一采用现代无箭头设计（NoButtons）；UploadHubPage 引入自适应滚动容器（QScrollArea）并优化树形列表最小高度（150px），确保 860x560 最小窗口下扫描与上传按钮绝对可见且不被遮挡。
- **首页任务卡片生命周期无缝联动**：重构 HomePage 任务看板，完整实现“空闲 ➔ 运行中（展示待传文件与 Album 摘要）➔ 实时进度更新 ➔ 空闲”全生命周期状态流转，移除冗余死代码并消除粗糙“无”字展示。
- **全局硬编码样式彻底移除**：彻底清理所有子组件及对话框中的行内硬编码 `setStyleSheet`，全面迁移至语义化 ObjectName 与动态 QSS 属性选择器，消除深浅模式切换时的视觉残留与色块错位。
- **超大规模列表渲染优化**：在媒体组扫描结果树加载过程中引入批量渲染更新挂起机制（`setUpdatesEnabled`），轻松应对 1,000–5,000 条大规模媒体列表挂载，界面零卡顿。

### 关键架构与稳定性加固

- **扫描线程退出安全（P0）**：在主窗口 `closeEvent` 中主动调用 `request_stop()` 协作中断扫描线程并设置 5 秒超时等待；若等待超时则以警告弹窗阻止退出并忽略事件，杜绝后台线程悬挂与退出崩溃。
- **异步化缓存占用统计（P1）**：设置页面的缓存大小统计全面迁移至后台工作线程 `CacheStatsWorker(QThread)`，彻底消除大缓存目录扫描造成的界面冻结。
- **动态配置读取保障（P1）**：引入统一配置访问代理 `get_config()` 与 `get_cfg()`，解耦模块导入时的静态绑定，动态适配热重载后的运行时配置。
- **Telegram 连接状态完全解耦（P1）**：将底层长连接就绪指示器从上传任务完成态解耦（引入 `_telegram_connected` 保持有效连接状态），任务结束不再错误将 TG 状态标记为未连接。
- **隐式反向依赖根除（P2）**：彻底移除所有子模块及对话框中的 `sys.modules.get("...main_window")` 动态反向检索机制，全部迁移至纯净的标准模块间单向调用。
- **代码重构与工具函数去重（P2）**：统一所有页面中的 `format_size` 工具函数，避免重复定义与逻辑分叉。
- **全量回归保障**：新增 `tests/test_beta4_stage2_redesign.py` 自动化测试集，总测试用例扩充至 302 项并通过 100% 验证。

## 1.9.3-beta3

### GUI 架构全面重构与视觉现代化

- **深色/浅色双模式热切换**：在侧栏顶部内嵌月亮 🌙 / 太阳 ☀️ 模式切换按钮，引入专业级浅色调色盘 `LIGHT_PALETTE` 与动态主题代理，支持整树 QSS 实时热刷新。
- **专职服务层解耦与无反向依赖**：将 `main_window.py` 拆解为 5 个专职 GUI 服务模块（`tools`, `config_service`, `history_service`, `cache_service`, `scanner`），彻底清除页面与对话框对主窗口的反向循环导入，主窗口代码量由 2019 行缩减至 826 行。
- 全面重构 PySide6 前端体系，建立清晰的分层架构（`theme` 设计系统、`components` 可复用组件、`dialogs` 模块化对话框、`pages` 独立功能页面）。
- 引入现代设计令牌系统（Palette）与自适应 QSS 样式表，提供统一配色、圆角卡片、呼吸状态徽章与清晰视觉层次。
- 侧边栏重构为品牌与状态集成的 `NavigationSidebar`，包含版本标识、活跃路由高亮以及 Telegram 底栏实时连接状态指示。
- 彻底移除 `main_window.py` 中历史遗留的重复代码与废弃实现（包括 `_LegacyUploadPage`、内嵌对话框及死代码），职责聚焦于主窗口生命周期调度与工作线程协调；并在窗口关闭时主动安全回收后台扫描线程。

### 页面与对话框模块化

- **概览看板（HomePage）**：全面升级为仪表盘架构，包含状态统计卡片、任务快捷入口与操作提示卡片。
- **任务中心（TaskPage）**：优化双进度条呈现（总进度与当前媒体组进度），实时展示动态上传速度、预估剩余时间（ETA）、格式化终端日志及安全停止/立即中断操作。
- **媒体上传页面（UploadPage / Video / Image / Mixed）**：统一源目录选择条、Telegram 目标卡片、搜索筛选工具栏、媒体组预览树与标题编辑交互。
- **未确认上传管理（InflightPage）**：9 列完整状态表格展示、对齐状态中文解析、详情抽屉与安全断点修复 / 确认未发送对账操作。
- **历史记录中心（HistoryPage）**：统计指标卡片、多字段搜索过滤、分页表格与清空历史操作。
- **系统设置与诊断（SettingsPage）**：运行环境依赖状态卡片、多组配置直达入口、数据与日志诊断路径、缓存与断点维护操作。
- **对话框体系解耦**：独立提取 `CaptionEditDialog`（多行编辑与实时字数计数）、`TargetDialog`（目标参数配置与分组规则）、`ConfigDialog`（基础配置与代理）、`ScanToolsDialog`（ExifTool、并发与超时配置）。

### 兼容性与质量保障

- 严格保持 Beta 2 底层数据结构与上传引擎完全兼容（`config.toml`、`history.json`、断点状态、`InflightJournal` 及缓存目录无缝读取）。
- PyInstaller 构建配置（`tdlib_media_uploader.spec`）同步覆盖所有新增 GUI 模块与组件。
- 新增针对 Beta 3 GUI 组件、设计主题、对话框及架构边界的自动化测试，全量 254 项基线测试 100% 保持通过。

## 1.9.3-beta2

### 上传安全与停止语义

- 未确认上传页面改为显示文件名/Album 摘要、源目录、文件数量、Telegram 目标、更新时间和错误；详情对话框保留全部源路径，旧版缺少 `items` 的记录显示明确 fallback。
- `CONFIRMED` journal 只能执行本地断点修复，禁止人工标记为“未发送”；启动任务时会优先使用 journal 快照恢复 UploadState，只有 checkpoint 成功后才清理保护记录。
- `CONFIRMED` checkpoint 恢复失败现在按“Telegram 已确认、本地断点待修复”的部分完成结果汇总，GUI 不再把它提示为普通上传失败或暗示可直接重传。
- 损坏或不可读的 journal 现在 fail-closed，保留文件路径和错误信息，不会被静默当作不存在而触发重复上传。
- GUI 区分“安全停止”和“立即中断”：安全停止等待当前 Album 正常完成，立即中断保留 UNKNOWN 保护并提示人工核对。

### 性能与测试

- InflightJournal 保留 direct-path 快速查找，并为 legacy/filename fallback 增加进程内 lazy index；写入、更新、人工处理和 finalize 会失效缓存。
- Image/Video V2 planner 和 state bridge 使用预构建 MediaItem identity lookup，检测未知项、快照不匹配和 duplicate identity，避免大任务中的重复线性匹配。
- Album 内 UploadState `sent_at` 统一使用一次 UTC 时间戳；移除确认无内部调用的 legacy image `format_duration` helper。
- 新增独立 journal、reconciliation、stop semantics、media lookup 和 inflight GUI 回归测试；保留 unittest/offline 测试结构，未新增上传速度限制。
- Windows 路径断言改用项目稳定路径语义；journal/reconciliation/Inflight GUI 历史 regression 已迁入对应 ownership 文件，未降低覆盖。

## 1.9.3-beta1

### TDLib 与混合上传修复

- 回退 `tdjson`/TDLib Python 绑定到 `1.8.64.post1`，避免 `1.8.67` 在当前上传实现中的兼容性问题。
- 混合上传的视频内容复用统一的视频 payload builder，确保 Photo + Video Album 始终带有有效的 `InputFile`。
- 在写入上传 journal 或发送 TDLib 请求前校验 Photo、Video、缩略图和 cover 的 `InputFile` 结构；空 payload 会明确失败，不再以 TDLib `InputFile is not specified` 的泛化错误结束任务。
- 上传失败诊断逐项记录内容类型、InputFile 类型、源路径存在性和大小，便于定位临时文件消失或构建异常。

### 回归验证

- 新增混合 Photo + Video 序列化、空 InputFile 发送前拦截、journal 不落 PREPARED 以及有效 Album 请求回归测试。
- 通过完整离线测试、PyInstaller Windows x64 与 macOS arm64 构建验证后发布 beta1。

## 1.9.1

### 本次重新发布修复

- ExifTool 批处理按已返回的 `SourceFile` 更新 GUI 进度；warning 不再让完整批次重复二分，只重试真正缺失的文件。
- 扫描取消会以明确的 cancelled 状态返回并显示“扫描已取消”，不会再把部分扫描伪装成 0 个文件的正常结果。
- 修复 `read_dates = false` 时登录成功后上传准备阶段调用 `None.strftime()` 的崩溃；未读取日期的视频继续保持 `capture_time = None`。
- ExifTool 路径保存前增加短时 `-ver` 校验，并拒绝后台不可用的 `exiftool(-k).exe`。
- 增加 623 文件进度、warning/缺失文件隔离、取消、FFmpeg 零调用和 63 个 Album 上传准备回归测试。

### 界面

- 设置与诊断页面支持滚动，用户数据目录和运行日志并排显示，避免小窗口中的内容重叠或截断。
- 编辑配置与扫描/外部工具设置分为两个入口，扫描稳定性、ExifTool、FFmpeg 超时和批次设置单独编辑。

### 数据与状态可靠性

- 用户数据统一收敛到 `data/`；Telegram 登录数据库和文件统一进入 `data/telegram/database` 与 `data/telegram/files`。
- video、image、mixed 共用媒体 identity 和 UploadState；Album identity 使用扫描 snapshot 并包含 source-root scope。
- Telegram target identity 统一 canonicalize；UNKNOWN journal 会阻止不确定发送结果自动重复上传。

### 网络盘和扫描

- SMB/NAS 扫描支持有界 retry、`scandir` 枚举中断恢复和多次 readiness 稳定快照检查。
- symlink/junction 不跟随；staging 使用带 marker 的受管目录，cleanup 不会删除非程序文件，并对 symlink、junction 和其他 reparse point fail closed。

### Telegram 上传

- Album 部分成功、失败、取消或超时进入 UNKNOWN，不自动整组重发。
- 普通账号视频精确限制为 `4000 × 524288 bytes`，Premium 精确限制为 `8000 × 524288 bytes`。
- Caption 长度按 TDLib 当前 `message_caption_length_max` 检查；single-instance 防止多个进程同时访问 TDLib、state 和 journal。

### 排序与 Album

- video、image、mixed 共用自然数字排序；数字按整数升序，多级路径逐 component 比较。
- mtime 模式按修改时间从旧到新，mtime 相同时使用同一自然路径排序作为稳定 tie-breaker。
- 视频日期只用于月份分组，不覆盖组内排序；完整 Album plan 在 preflight 前固定，deferred 文件不会导致后续文件补位或重新分组。

### 构建与验证

- Windows x64 与 macOS arm64 均通过 offline regression、PyInstaller 构建、打包 `--self-test`、包验证和制品上传。
- Windows 自检配置 UTF-8 输出并安全处理不可表示字符；macOS DMG 针对偶发的 `hdiutil Resource busy` 增加有界重试。
- `VERSION` 作为唯一版本来源，构建包文件名、DMG 卷标和发布标题均从该文件读取。

## 1.9.0

### 本次可靠性与排序修复

- 文件名和目录排序统一按自然数字比较并按数值从小到大排列；例如 `x.41` 会排在 `x.409` 和 `x.410` 前，视频、图片和混合模式使用同一规则。
- 混合模式只把一级子文件夹作为组，根目录直接放置的媒体会忽略并提示；图片和视频扩展名直接继承各自配置。
- 混合、视频和图片的 Album 计划先基于完整扫描建立，预检或上传前暂时不可读的文件不会让后续文件向前补位。
- 新增文件快照、稳定性检查、读探针和有限重试；ExifTool 明确读取扫描所得文件列表，异常批次会重试并二分隔离，FFmpeg 媒体信息、封面和图片压缩增加超时。
- 可选启用本地暂存，把 SMB/NAS 源文件在发送前复制到 `data/cache/staging` 的受管目录；只清理程序自己的暂存副本。
- 目录发现阶段新增可取消的 `scandir/stat` 重试与退避；本地和网络盘可分别配置稳定性检查次数、间隔及 I/O 并发。
- 外部进程统一使用可取消通信封装，持续排空 stdout/stderr，支持超时、优雅终止和强制回收，避免大批量 ExifTool/FFmpeg 管道阻塞。
- 新增 `data/upload_inflight` 发送日志；Album 在断点持久化前保持 `CONFIRMED` 记录，超时、断线、取消或部分成功进入 `UNKNOWN`，避免下次静默重复上传。
- 未确认上传记录现在保存源文件快照并绑定 Telegram 目标；人工确认“已发送”会先写入对应断点，成功后才清理日志，GUI 侧栏提供带二次确认的处理入口。
- 扫描根目录和 `scandir` 枚举中途的网络错误会按瞬时/永久错误分类并有限重试；稳定性检查严格遵守配置的间隔，并发预检在保持输出顺序的同时继续补充后续任务。
- 本地暂存支持 `off`、`network`、`always` 三种模式，成功后清理与旧版 `enabled` 开关均可配置；新增 ExifTool 批次大小和重试次数设置。
- Windows 打包自检会在输出中文路径前配置 UTF-8 编码并用替换策略处理不兼容字符，避免控制台代码页导致自检失败。
- macOS DMG 创建针对 runner 偶发的 `hdiutil Resource busy` 做有限重试；其他磁盘映像错误仍会立即失败并保留诊断信息。

### 混合上传

- 新增独立“混合上传”页面：按 `mixed_dir` 下的一级子文件夹建立组，递归收集图片和视频，并在同一个 Telegram Album 中混合发送。
- 每组数量可设为 1–10；超过上限会拆分为多个 Album，默认使用文件夹名称作为组标题。
- 新增 `[telegram.mixed]`、`[mixed]` 配置，以及独立的 `data/state/mixed` 断点和 `data/captions/mixed.json` 标题存储。
- 混合模式支持文件名与文件名序号开关，文件名 Caption 统一只保留 stem，不显示最后的扩展名。

### 扫描稳定性

- ExifTool 现在读取 Python 已确认的文件列表，使用 UTF-8 参数流和有界批次；空输出、超时、异常 JSON 或网络盘瞬时失败会重试并隔离到单文件，不再让整次扫描失败。
- 视频、图片和混合上传在预检及实际上传前都会重新验证文件可读性和扫描后的大小/修改时间变化；暂时不可读项目标记为可重试的 deferred 状态。
- GUI、任务中心、历史记录、缓存清理、目标配置和预览全部改为显式支持视频/图片/混合三种类型。

### 兼容性与验证

- V1.9 使用全新的 `data/` 用户数据布局；复制整个 `data/` 即可备份或迁移 V1.9 数据，不读取旧版散落状态文件。
- TDLib 登录数据库和文件缓存统一放在 `data/telegram/database`、`data/telegram/files`，不再写入程序资源目录或 PyInstaller `_internal`。
- 增加混合扫描、混合 Photo + Video 内容、stem 文件名、ExifTool 空输出和文件稳定性回归测试。
- 增加自然路径排序、扫描重试、外部进程大输出/取消回收、暂存生命周期和发送日志回归测试；排序规则保持目录优先、数字升序。
- 修复 GUI 中“文件名带序号”选项在关闭文件名列表时被禁用、无法取消选中的问题；现在视频和混合上传都可独立保存该格式设置。

## 1.8.11

### 扫描与预检性能

- 合并 PR #11：mtime 排序改用 `os.stat`，减少大量文件排序时的路径对象创建开销。
- 目录扫描改为有界的迭代式 `os.scandir` 遍历，保留扩展名筛选和网络目录容错，不受嵌套目录深度影响。
- 图片和视频预检保持并发处理，同时限制排队任务数量，避免大目录一次性创建大量 Future。
- 并发预检使用线程安全的媒体信息缓存，减少重复的 Pillow/FFmpeg 读取。
- 缓存统计只读取一次目录项属性，并跳过符号链接和 Windows junction，减少 I/O 并避免意外遍历外部目录。

### 兼容性与验证

- 保留 `foo.`、`foo..` 和 `.hidden` 等文件名与旧版 `Path.suffix` 一致的扩展名行为。
- 增加 mtime 成功/回退路径及扩展名边界的离线回归测试。
- ExifTool 批量读取通过 UTF-8 参数流传递扫描目录，并启用 Unicode 文件名处理，修复 Windows 中文/特殊字符目录导致的日期扫描失败。
- 新增“读取视频日期信息”开关；关闭后跳过 EXIF、媒体创建日期和 mtime，按文件名排序并固定分组，只读取文件名和文件大小。
- 发布版本统一更新为 1.8.11，Windows/macOS GitHub Actions 继续使用同一套源码构建。

## 1.8.10

### 视频分组与标题

- 视频固定分组改为可选择 1–10 个一组，保留按日期分组模式并兼容旧版 `force_ten_per_album` 配置。
- 新增组标题、文件名列表、文件名序号三个独立选项，集中放入“视频分组与标题”设置区。
- 新增视频扫描排序，可在修改时间和文件名之间二选一；固定分组会按所选顺序取视频。
- 重排视频目标与配置窗口，按上传目标、日期读取、视频分组与标题、上传前处理分区。

## 1.8.9

### 日期读取与扫描速度

- 日期优先级固定为 EXIF → 可选的媒体创建日期 → 文件修改日期，修复媒体日期可能抢在 EXIF 前面的情况。
- 新增 `read_media_creation_date` 配置和 GUI 开关；关闭后跳过媒体创建日期字段，保留 EXIF 和 mtime 逻辑。
- 保留 ExifTool 一次批量读取；已有 EXIF/内嵌日期的视频直接使用日期，不启动 FFmpeg。
- 缺少可用日期的视频最多同时读取 4 个文件，每个文件只启动一次 FFmpeg，并显示媒体日期扫描进度。
- 关闭 `read_media_creation_date` 后跳过 FFmpeg 日期回退，直接按缺失日期策略处理。
- 预览文件的日期列提示会显示实际日期来源，便于确认使用的是 EXIF、媒体日期还是 mtime。

## 1.8.8

### 跨平台发布与上传限制

- macOS Apple Silicon 改为构建 `.app` 后制作 DMG；DMG 内含 `Applications` 文件夹别名，方便拖放安装。
- 视频超过约 4 GB、图片超过 10 MiB 时在扫描阶段提示并记录日志；视频上限按 Telegram 的精确字节边界计算，超限视频跳过，超限图片默认跳过。
- 可选使用已有 LGPL FFmpeg 压缩超限图片；压缩延迟到用户确认上传且实际处理图片时，原文件不修改，失败按单图记录并跳过。
- Windows 构建校验 EXE 嵌入图标、Qt 图标资源和稳定 AppUserModelID，降低打包后任务栏图标缺失风险。
- README 补充 macOS DMG 使用方式、下载校验、未签名/未公证提示和媒体处理风险。

## 1.8.7

### 稳定性与诊断

- 上传前逐个检查待上传的视频媒体信息和封面；无法读取的视频会被跳过，其他视频继续上传。
- 上传过程中才变得不可读的媒体也会从当前 Album 隔离，避免单个坏文件中断整批任务；图片上传采用同样的处理。
- 跳过文件的完整路径、异常原因和任务结果会写入持久化 `logs/app.log`；TDLib 原生日志写入 `logs/tdlib.log`。
- “清理所有缓存”现在同时删除持久化日志；日志目录和应用数据目录结构会保留。
- 修复损坏或未完整写入的封面缓存自动阻塞后续上传的问题，并保留 FFmpeg 错误摘要。

### 发布与许可

- Windows 构建验证打包后的 Qt/任务栏图标仍存在，并保留稳定的 Windows AppUserModelID。
- 项目原创代码、文档和界面资源改用 GNU GPL v3.0 only（GPL-3.0-only）；第三方组件仍遵循各自上游许可证。

## 1.8.5

### 跨平台发布

- Windows x64 与 macOS Apple Silicon arm64 使用同一套 GUI、上传核心和配置功能，并在 GitHub Actions 中并行构建。
- 新增 macOS `setup.sh` / `run.sh` / `.command` 入口和 `TDLib Media Uploader.app` 打包流程。
- macOS 发布版把配置、TDLib 登录数据库、断点、标题和缓存放到用户 Application Support 目录，避免写入只读 `.app` 包。
- macOS 构建从 FFmpeg 7.1.1 官方源码生成 LGPL arm64 FFmpeg，排除 `imageio-ffmpeg` wheel 自带二进制，并检查 GPL/nonfree 构建标志。
- Release 同时提供 Windows x64 ZIP、macOS arm64 ZIP 和 `SHA256SUMS`，并附带项目许可、署名与第三方组件清单。
- README 增加官方下载核验、未签名/未公证提示、个人凭据保护和 Telegram 使用风险说明。

### 兼容性

- TDLib `system_version` 按当前操作系统设置，不再把 macOS 设备报告为 Windows。
- 配置路径支持 `~` 和环境变量；示例路径与 ExifTool 提示改为跨平台写法。
- macOS 启动前清除 Qt 插件可能携带的隐藏文件标记，避免 `cocoa` 平台插件无法加载。
- Windows 启动前设置稳定的 AppUserModelID，并继续写入 EXE/Qt 图标，改善任务栏图标显示与窗口归组。

## 1.8.4

### 操作与文案

- 图片预览移除重复的媒体组父行；视频保留月份分组。
- 新增文件/路径/标题搜索和“只看待上传”。筛选仅影响显示。
- 标题编辑合并为一个窗口，支持多行文字和实时预览；增加明确的编辑按钮。
- 目录支持粘贴后按 Enter 保存，选择目录后直接保存。
- 日期与排序选项使用中文说明，保留原配置值。
- README 按首次使用、上传规则、配置和源码运行重新整理，移除旧终端操作及重复说明。

### 效率

- 每次构建上传计划只解析一次标题 JSON；保存时仍重新读取磁盘以保留其他已有记录。
- 视频预览一次构建所有月份计划，减少重复读取标题数据。
- 目录枚举对每个匹配文件只读取一次属性；预览内复用断点检查结果。
- 保存标题只更新当前行，保留展开状态，避免重建整个文件列表。

### 正确性

- 修改配置、重新扫描或完成任务后清除旧预览，防止旧计划继续启动。
- 扫描期间禁止启动上传；扫描/上传期间禁止修改配置及相关标题。
- 配置使用临时文件替换；加载失败时恢复原配置。
- 非法 API ID 显示错误，不再静默替换成示例值。
- 无媒体文件时显示明确提示，标题保存失败时保留错误信息。

保留原有视频/图片上传、月份/十个一组、标题与文件名清单、封面、独立目标、代理、断点、缓存管理和历史记录。

测试：`python -m unittest discover -s tests -v`。测试使用临时数据，不登录 Telegram，也不向群组发送消息。
