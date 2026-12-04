# 水豚噜噜 macOS 版

## 使用

在 Finder 中解压与你的芯片对应的 ZIP，双击 `Lulu.app`。独立应用包内带 Python、Tk 和运行所需的动画素材。噜噜出现在桌面角落，顶部菜单栏有它的头像。右键或按住 Control 点击噜噜，可以打开互动菜单。

- 菜单栏的「显示 / 隐藏噜噜」可暂时收起桌宠。「恢复互动并显示」会退出纯观赏并重新显示噜噜。
- 「纯观赏（点击穿透）」开启后，通过菜单栏恢复鼠标互动。
- 「大小与屏幕设置」可以选屏幕和调整尺寸。「生活提醒」可以设置或预览提示。
- 正常运行的偏好保存在 `~/Library/Application Support/LuluPet-Motion-Preview/settings.json`。

当前 Intel 验收包和 Motion 24 R3 Apple 芯片包使用临时签名。若系统拦截，请先核对收到的文件与验收记录里的 SHA-256，再按 macOS 对受信任应用的提示处理。正式对外分发时，为各架构包完成 Developer ID 签名和 Apple 公证。 [Apple 关于打开应用的说明](https://support.apple.com/en-us/102445) · [Apple 公证文档](https://developer.apple.com/documentation/security/notarizing-macos-software-before-distribution)

## 设计

Windows 保留原有的 Tk 窗口和系统托盘接入。Mac 使用 Aqua Tk 管理窗口和输入，AppKit 绘制透明桌宠与道具，并提供菜单栏和避开菜单栏、Dock 的屏幕工作区。Retina 坐标使用 macOS 逻辑点，避免按背板像素重复放大角色。菜单、动画、橘子玩法和提醒状态走共用的 Python 代码。

两种芯片分别产生 `macOS-x86_64.zip` 和 `macOS-arm64.zip`。这样可以分别验收 Python、Pillow、Pymunk、PyObjC 和 Tk 的原生二进制。源码、版本号、测试入口和操作步骤相同。

## 在 Intel 或 Apple 芯片 Mac 上构建

在带图形登录会话的目标 Mac 上使用原生 Python 3.12 和 Aqua Tk 8.6。Intel 验收使用 [python-build-standalone 20251217](https://github.com/astral-sh/python-build-standalone/releases/tag/20251217) 的 CPython 3.12.12 和 Tcl/Tk 8.6.14。对应的安装包为 `x86_64-apple-darwin-install_only` 或 `aarch64-apple-darwin-install_only`。构建还会调用 `iconutil`、`lipo`、`codesign` 和 `ditto`。

在仓库根目录或解压的 `Lulu-Source` 目录运行，将带 Aqua Tk 的原生 Python 加入 `PATH`。Apple 芯片应在原生 arm64 终端中构建。

```sh
python3.12 -c 'import platform, tkinter; print(platform.machine(), tkinter.TkVersion)'
python3.12 -m venv .venv
.venv/bin/python -m pip install -r requirements-macos.txt
python_base=$(.venv/bin/python -c 'import sys; print(sys.base_prefix)')
export TCL_LIBRARY="$python_base/lib/tcl8.6"
export TK_LIBRARY="$python_base/lib/tk8.6"
.venv/bin/python src/main.py --smoke-ms 5000
.venv/bin/python tools/build_macos.py
```

第一条命令应显示 `x86_64 8.6` 或 `arm64 8.6`。上面的 Tcl/Tk 路径适用于所列独立 Python 发行包，其他 Python 发行包使用自己的库路径。构建器会根据运行架构命名 ZIP，将 Python 和依赖放进 `.app`，并检查解压后的签名和资源。正式签名时，可给构建命令传入 `--codesign-identity`，之后按 Apple 公证流程处理。 [PyInstaller 的 macOS 打包与签名说明](https://pyinstaller.org/en/stable/feature-notes.html#macos-multi-arch-support)

## 在对应芯片实机验收

在与构建相同的架构上运行这套检查。验证器从 ZIP 解包，经 LaunchServices 启动软件，并检查签名、Mach-O 架构、自带 Tcl/Tk、菜单栏和动画解码。临时会话会点击橘子并记录从投出到送回的各阶段，也会在捧杯等待时模拟点击，检查回复气泡。

```sh
arch=$(.venv/bin/python -c 'import platform; print(platform.machine())')
version=$(PYTHONPATH=src .venv/bin/python -c 'from lulu_pet.version import VERSION; print(VERSION)')
.venv/bin/python tools/verify_macos.py \
  --archive "dist/Lulu-$version-macOS-$arch.zip" \
  --output "dist/verify-macos-$arch.json"
PYTHONPATH=src .venv/bin/python -m unittest discover -s tests -p test_macos_desktop.py -v
```

实机回归时也可从 Finder 启动，亲手检查拖动、右键以及纯观赏后恢复。若有外接屏，分别试试跨屏移动、尺寸调整和拔除屏幕后回到可用屏幕。若要发布，从同一份源码归档构建两个 Mac 包，把它们与 Windows 包一起挂到同一个 GitHub Release。
