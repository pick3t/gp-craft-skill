# 本机参考配置（Reference Example，非强制绑定）

以下以 WSL2、RTX 4090、CUDA 与可选 Linux bubblewrap 为例。通用 [Mode 5 工作流](audio-transcription.md) 可直接在 CPU 上运行，不依赖这套目录、显卡或隔离器。

## 专用环境

在技能根目录执行。将解释器、虚拟环境和模型放在一个专用目录中。若虚拟环境链接到另一个目录的基础 Python，须保证该解释器和标准库也在隔离环境可见的范围内。下例使用 uv 安装独立解释器。

```sh
RUNTIME="$HOME/.cache/audio-transcription"
export UV_PYTHON_INSTALL_DIR="$RUNTIME/python"
uv python install 3.11 3.10 --no-bin
uv venv --managed-python --python 3.11 "$RUNTIME/env-core"
uv venv --managed-python --python 3.10 "$RUNTIME/env-basicpitch"
CORE="$RUNTIME/env-core/bin/python"
BASIC="$RUNTIME/env-basicpitch/bin/python"
MODELS="$RUNTIME/checkpoints"
uv pip install --python "$CORE" -r requirements/audio-core.txt
sed 's/^onnxruntime>=/onnxruntime-gpu>=/' requirements/audio-basicpitch.txt | uv pip install --python "$BASIC" -r -
"$CORE" -m scripts.audio_to_gp8.mir.models "$MODELS"
python3 -m scripts.audio_to_gp8 preflight
```

按本机驱动选择兼容的 CUDA、PyTorch 和 ONNX Runtime GPU 版本。若只要 CPU，直接使用原来的 Basic Pitch 分组文件并传 `--device cpu`。用 `uv pip check --python "$CORE"` 和 `uv pip check --python "$BASIC"` 分别检查依赖。

## 隔离运行

```sh
python3 -m scripts.audio_to_gp8 run ../recording.flac ../isolated-take \
  --core-python "$CORE" --basic-python "$BASIC" --checkpoints "$MODELS" \
  --device cuda --sandbox "$RUNTIME"
```

启动器只读挂载所选运行时、脚本、系统运行库和匿名输入，另提供可写的 `/work`、`/out` 与临时空间。运行时目录不要混放原件、其他项目或凭据。需要 GPU 时按设备可用性提供计算设备和动态库。网络命名空间与 seccomp 限制网络和虚拟机套接字。若策略或内核阻止启动，程序直接失败。去掉 `--sandbox` 会显式改用普通本地进程。

已在上述挂载环境中时，工作目录为 `/code`。入口检查命令为 `python3 -B -m scripts.audio_to_gp8.worker --job / --verify-only`。实际执行由宿主传入解释器和检查点路径，工作进程不会向父目录寻找宿主。FFmpeg 预检、MP3 编码和试听验收固定在宿主，沙箱不依赖 FFmpeg。

## 使用本地六轨适配器

默认流程使用 Demucs，无需另建环境。如需外部吉他轨，将已审查的脚本、独立解释器、资源和[插件配置](audio-transcription.md#可选吉他分轨插件)放在 `$RUNTIME` 内的专用子目录。请自行确认第三方模型许可。挂载范围外的依赖在沙箱中不可见。不要把运行时目录设为整个主目录。

```sh
python3 -m scripts.audio_to_gp8 run ../recording.flac ../plugin-take \
  --core-python "$CORE" --basic-python "$BASIC" --checkpoints "$MODELS" \
  --device cuda --sandbox "$RUNTIME" --guitar-plugin "$RUNTIME/adapter/plugin.json"
```

此例要求插件有效。若只想在安装齐全时使用，可省略 `--guitar-plugin` 参数并设置 `GP_GUITAR_PLUGIN="$RUNTIME/adapter/plugin.json"` 环境变量。检查清单中的 `models.guitar.backend`。外部后端显示 `external`，回退显示 `htdemucs_6s`。无论选择哪种吉他输入，都保留原混音与 Demucs 鼓轨的节拍检测。

## 可选全链路合成回归

```sh
GP_CRAFT_TEST_BASIC="$BASIC" GP_CRAFT_TEST_CHECKPOINTS="$MODELS" \
  GP_CRAFT_TEST_SANDBOX="$RUNTIME" GP_CRAFT_TEST_DEVICE=cuda \
  "$CORE" -m unittest discover -s tests -v
```

仅设置前两个变量也能运行模型测试，默认自动选择设备，不启用隔离。测试从临时合成信号开始，验证严格结构、同步、alphaTab、左右声道和同事件重复编译。要验证不同宿主版本，可将测试命令中的解释器换为已安装数值测试依赖的目标 Python，并设置 `GP_CRAFT_TEST_CORE="$CORE"` 供模型推理使用。没有模型时，运行普通单测即可检查标准库工具，数值测试另需 NumPy、SciPy 和 SoundFile。
