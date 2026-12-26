# 第三方许可清单

审计基线：`requirements.txt`、`requirements-build.txt`、PyInstaller one-folder
Windows x64 构建、PyInstaller macOS arm64 `.app` 构建、Debian amd64 DEB 构建，以及源码中实际导入的模块。
审计日期：2026-09-06。

本文件是随源码和各平台安装包 分发的许可索引，不替代各上游项目的完整许可文本。
第三方组件不受根目录 `LICENSE` 的 GPL-3.0-only 条件覆盖；下表中的组件仍按
自己的许可证使用。发布新版本或升级依赖时，应重新核对对应版本的上游文本。

## 结论

- 本项目原创代码、文档和界面资源采用 GPL-3.0-only。依赖审计没有发现会额外
  要求本项目采用更强 copyleft 条件的第三方 GPL/AGPL 依赖。
- `PySide6/Qt` 和 FFmpeg 属于需要特别处理的弱传染性运行库：它们不会自动要求
  改变本项目已经采用的 GPL-3.0-only 许可；便携包必须保留许可说明，并且不能
  阻止用户替换 LGPL 运行库。
- `imageio-ffmpeg` 的 Windows、macOS 和 Linux wheel 会附带一个 FFmpeg 可执行文件；该 wheel
  的构建选项并不适合作为本项目的固定发布来源。因此平台构建 workflow 使用 `--no-binary`
  只安装 Python wrapper，Windows 构建固定下载 BtbN 的 LGPL 版本，macOS 和 Debian 构建从
  FFmpeg 官方源码编译对应架构的 LGPL 版本，并检查 SHA-256、`-version` 构建标志和
  随包的 `LICENSE.txt`。
- 代理功能没有新增 Python 运行时依赖。程序直接使用 TDLib 的 `addProxy`、
  `editProxy`、`enableProxy` / `disableProxy` 接口和 `proxyTypeSocks5`、
  `proxyTypeHttp`、`proxyTypeMtproto` 类型，因此代理认证信息仍由本地
  `config.toml` 保存并按 TDLib 条款处理。
- FFmpeg 的具体许可取决于构建选项。当前固定构建没有 `--enable-gpl` 或
  `--enable-nonfree`，并随包提供 LGPLv3 文本；若以后更换构建，必须重新审计。
- PyInstaller 的 bootloader 带有 GPL Bootloader Exception，可将 bootloader
  嵌入组合程序；该例外说明 bootloader 的许可关系，不替代本项目 GPL-3.0-only
  许可或第三方组件各自的许可证。PyInstaller 仅是构建依赖，但其例外说明仍
  列入本清单以便追溯。
- 根目录 `LICENSE` 的 GPL-3.0-only 条件适用于本项目原创内容，不能替代或覆盖
  LGPL、Boost、MIT、BSD、PSF 等第三方条款。

## 组件矩阵

| 组件 | 版本/来源 | 上游许可证 | 是否强传染 | 对本项目的影响与处理 |
| --- | --- | --- | --- | --- |
| `tdjson` | `1.8.72`，`requirements-lock.txt` | MIT（Python 绑定；wheel 内含预编译 TDLib） | 否 | 保留 MIT 条款；同时遵守 wheel 内 TDLib 的独立许可证。 |
| TDLib | `tdjson` wheel 内的原生库 | Boost Software License 1.0 | 否 | 允许组合和再分发；保留上游许可链接。 |
| tzdata | `2026.6` | Apache-2.0 | 否 | 随包保留 tzdata 分发元数据中的许可证和署名。 |
| Pillow | `13.0.0` | MIT-CMU | 否 | 许可宽松，但分发时保留上游许可与署名说明。 |
| `imageio-ffmpeg` | `0.8.1`；平台构建 workflow 使用 `--no-binary imageio-ffmpeg` | BSD 2-Clause | 否 | 仅使用 Python wrapper；不把其 wheel 内置的 FFmpeg 二进制放进发布包。 |
| FFmpeg（Windows） | BtbN `autobuild-2026-10-31-12-59`，`ffmpeg-n9.0.2-39-g7adfbe40dc-win64-lgpl-shared-9.0.zip`；[构建来源清单](tools/ffmpeg-windows.json) | LGPLv3（随包 `tools/ffmpeg/LICENSE.txt`） | 否，LGPL 为弱传染 | 构建 SHA-256：`e907b01fa4783913151237e37df2a10fa97d99a1598a021bf59d4ae62ffed4c0`；构建标志不含 `--enable-gpl` / `--enable-nonfree`。本项目通过子进程调用可执行文件，不与 Python 源码静态合并；发布包保留许可证、固定资产来源和可替换/源码获取信息。 |
| FFmpeg（macOS、Debian） | 官方源码 `9.0.2`，macOS 编译 arm64，Debian 编译 amd64 | LGPLv3（随包 `tools/ffmpeg/LICENSE.txt`） | 否，LGPL 为弱传染 | 使用 `--disable-gpl --disable-nonfree --enable-version3 --enable-static --disable-shared`；源码归档 SHA-256：`8c3850283eb25fa026482078a04051e0be17347b09ef81a0849bec15a96e002e`；构建信息写入 macOS 包的 `FFMPEG_BUILD_INFO.txt`，Debian 包保留 `_internal/tools/ffmpeg/BUILD_INFO.txt`，均检查 `-version` 输出和架构。 |
| PySide6 Essentials / Qt for Python | `6.12.0` | Community Edition：LGPLv3/GPLv3（另有商业版） | LGPL 为弱传染；GPL 模块为强传染 | 当前代码导入 `QtCore`、`QtGui`、`QtWidgets`、`QtSvg`；不要新增 GPL-only Qt 模块。便携包不能阻止替换 Qt DLL，并应保留许可入口。 |
| PyInstaller | `6.22.3`，仅构建依赖 | GPL-2-or-later + Bootloader Exception；运行时 hook 为 Apache-2.0 | 例外覆盖嵌入 bootloader | one-folder EXE 可继续使用；不把 PyInstaller 的普通 GPL 源码当作项目代码分发。 |
| Python | 3.13 运行时/构建环境 | PSF License 2.0 | 否 | PyInstaller 可能带入 Python 运行时；保留 Python 许可来源。 |
| ExifTool | 可选外部工具，不随仓库提交 | 由 ExifTool 上游另行规定 | 不纳入本包审计 | 用户自行放入 `tools/exiftool.exe` 或 `tools/exiftool` 时，应同时遵守 ExifTool 的分发条款。 |

Qt、TDLib 和 FFmpeg 的发行包还可能包含由其他作者提供的 ICU、OpenSSL、zlib
或编解码器等材料；这些材料不一定与主项目使用同一许可证。它们的具体范围
取决于实际 wheel、Qt DLL 和 FFmpeg 构建，本清单通过上游来源链接指向对应的
  完整清单，不把这些二进制误归入本项目 GPL-3.0-only 许可。

## 分发检查

每个源码包和便携 ZIP 都应包含：

1. `LICENSE`（本项目原创内容的 GPL-3.0-only 条件）；
2. `ATTRIBUTION`（Maximum 署名）；
3. `THIRD_PARTY_LICENSES.md`（本清单）；
4. 随 Qt、TDLib、Pillow、`imageio-ffmpeg` 和 FFmpeg 二进制一起提供的上游
   许可/来源信息，或指向对应版本完整文本和源码的可访问链接；便携 ZIP 还应
   包含对应平台 FFmpeg 的 `LICENSE.txt` 和构建来源信息。

平台构建 workflow 会在打包前下载或编译并校验 LGPL FFmpeg。两个平台都会执行
`ffmpeg -version` 检查；如果输出包含 `--enable-gpl` 或 `--enable-nonfree`，构建会失败，不生成可
发布 ZIP。这样可把 FFmpeg 的条件性强传染风险挡在发布流程之外。

发布者不要把 `config.toml`、Telegram 登录数据、上传断点或本地媒体文件放入
发行包。若升级未锁定的依赖，需重新执行本清单审计，尤其是 PySide6 的模块
许可和 FFmpeg wheel 的构建选项。

## 上游来源

- [`tdjson` 1.8.72（PyPI）](https://pypi.org/project/tdjson/1.8.72/)
- [TDLib 许可证](https://github.com/tdlib/td/blob/master/LICENSE_1_0.txt)
- [TDLib 代理 API：addProxy](https://core.telegram.org/tdlib/docs/classtd_1_1td__api_1_1add_proxy.html)
- [Pillow 许可证](https://github.com/python-pillow/Pillow/blob/main/LICENSE)
- [`imageio-ffmpeg` 许可证](https://github.com/imageio/imageio-ffmpeg/blob/main/LICENSE)
- [FFmpeg 许可与合规说明](https://ffmpeg.org/legal.html)
- [FFmpeg 9.0.2 官方源码归档](https://ffmpeg.org/releases/ffmpeg-9.0.2.tar.xz)
- [BtbN Windows LGPL 构建发布页](https://github.com/FFmpeg-Builds/FFmpeg-Builds/releases/tag/autobuild-2026-10-31-12-59)
- [BtbN/FFmpeg-Builds 构建说明与源码入口](https://github.com/FFmpeg-Builds/FFmpeg-Builds)
- [Qt for Python 许可说明](https://doc.qt.io/qtforpython-6/)
- [Qt 组件许可说明](https://doc.qt.io/qt-6/licensing.html)
- [PyInstaller COPYING 与 Bootloader Exception](https://github.com/pyinstaller/pyinstaller/blob/develop/COPYING.txt)
- [Python 许可说明](https://docs.python.org/3/license.html)
