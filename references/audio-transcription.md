# Mode 5 · 纯音频听音扒带（Audio-to-GP8）

输入一份有权处理的本地录音，得到可编辑的 GP8 多轨初稿、逐小节时间轴和人工复核清单。已有谱只需对轨时用 [Mode 2](workflows.md#mode-2--内嵌原曲与逐小节同步)。素材、模型、任务目录与分发用文件都放在仓库外。

## 准备依赖

| 层 | 需要什么 | 用途 |
|---|---|---|
| 通用核心 | Python 3.9+ 标准库 | GPIF、ZIP、节奏切分、指法、视图、编译与严格校验。可单独导入 [compile_score](../scripts/audio_to_gp8/compiler.py) |
| 宿主音频与回读 | FFmpeg、ffprobe、Node.js 18+，技能根目录运行 `npm install --no-audit --no-fund` | 真实编解码、准备输入、alphaTab 独立读回和试听验收。出 PDF 才需要 Chromium，见[排谱依赖](workflows.md#依赖) |
| [audio-core](../requirements/audio-core.txt) | 独立 Python 环境，建议 3.11，匹配的 PyTorch 与 torchaudio，NumPy、SciPy、SoundFile、Beat This、torchcrepe、Demucs | 节拍、连续基频、信号分析和可选分轨。SoundFile 需要支持 FLAC 的 libsndfile |
| [audio-basicpitch](../requirements/audio-basicpitch.txt) | 另一 Python 环境，建议 3.10，Basic Pitch 与 ONNX Runtime | 多音激活、起音、连续轮廓与短音检测。与主环境只交换匿名 WAV、数组和 JSON |
| 可选吉他分轨 | 自行准备并核验的本地 Python 适配器、模型与依赖 | 只导入吉他信号。默认无需此层，其他声部仍由 Demucs 分离 |
| 可选隔离 | Linux bubblewrap、libseccomp、允许非特权用户命名空间 | 只隔离分析和编译进程。详见[本机参考配置（非强制绑定）](audio-local-example.md) |

Basic Pitch 0.4.0 在非 macOS 的 Python 3.11+ 上声明了较旧的 TensorFlow 依赖，Python 3.12 可能找不到兼容包。独立的 Python 3.10 环境可使用 ONNX 推理，避免让这一限制影响通用核心或主分析环境。分组文件列出直接依赖，不锁定特定显卡或操作系统。请按设备安装匹配的 PyTorch 发行包，ONNX 的 CPU 和 GPU 发行包只选一个。

以下命令均从技能根目录执行。示例用 POSIX shell，其他平台传入各自解释器的完整路径，虚拟环境不需要激活。

```sh
python3.11 -m venv ../audio-core
python3.10 -m venv ../audio-basicpitch
CORE=../audio-core/bin/python
BASIC=../audio-basicpitch/bin/python
MODELS=../checkpoints
"$CORE" -m pip install -r requirements/audio-core.txt
"$BASIC" -m pip install -r requirements/audio-basicpitch.txt
"$CORE" -m scripts.audio_to_gp8.mir.models "$MODELS"
python3 -m scripts.audio_to_gp8 preflight
```

只有安装和显式执行 `mir.models` 时需要联网获取缺少的依赖或检查点。请先确认对应的第三方许可。已有离线缓存时，上述模型命令只核对所需文件的 SHA-256。可为它加 `--no-separate` 只准备节拍模型。运行前校验本地节拍、按需分轨、torchcrepe 和 ONNX 权重，缺失或内容不符会停止。仓库不分发权重。

## 一次运行

```sh
python3 -m scripts.audio_to_gp8 run ../recording.flac ../take \
  --core-python "$CORE" --basic-python "$BASIC" --checkpoints "$MODELS" --device auto
```

- `../take` 必须尚不存在。保留原始录音，失败时检查阶段日志，重试使用新目录。默认以当前解释器运行 audio-core，可显式指定。单独录制的吉他可加 `--no-separate`，直接分析混音，缺少独立鼓、贝斯与键盘证据时不推断这些声部。
- `--device auto` 分别探测 PyTorch 和 ONNX 可用后端，可混用。`cpu` 两者都用 CPU，`cuda` 要求两者均能初始化 CUDA。探测信息写入清单。不要把提供程序名称解读为所有算子都在 GPU 上执行。
- 运行自动执行 `preflight`。宿主在内存合成 250 ms 立体声短音，逐一编码 WAV、FLAC、MP3，用 ffprobe 验声道和采样率，再解码校验帧数与信号。无损格式逐字节比较，MP3 容许编码延迟。若显示 `libblas.so.3` 等加载错误，先修复**宿主** FFmpeg 的依赖链。若错误在 `extract_probe` 或 `basicpitch_probe`，检查相应分析环境、权重及可见动态库。
- 宿主只读取第一条音频流，去掉封面、章节和标签，生成 44.1 kHz、立体声、16 位两块式 RIFF PCM 和 224 kb/s 内嵌 MP3。以解码 PCM 第 0 帧为零点，时间单位为立体声采样帧。录音哈希和代码指纹保留在宿主，工作进程验证输入清单。去掉元数据仍可能听出作品，默认本地运行也不提供文件系统隔离。

## 可选吉他分轨插件

默认使用 `htdemucs_6s` 的全部分轨。仅在已有可信六轨模型时启用插件。请自行确认代码、检查点和数据的许可、来源及使用范围。仓库不附带外部模型、权重或安装脚本。插件是能执行任意本地操作的 Python 程序。校验摘要只能检测内容变化，不能证明代码安全或轨道标签正确。先用自有录音核听独立吉他轨，确认没有误取人声或伴奏总线。

- 希望插件可用时优先用它，可为宿主 `run` 设置环境变量 `GP_GUITAR_PLUGIN`，值为配置文件路径。配置、解释器、脚本或所列资源缺失时回退到 Demucs。清单的 `models.guitar.fallback` 会记录原因。
- 要求固定后端时，传 `--guitar-plugin ../adapter/plugin.json`。该参数优先于环境变量，缺失时直接停止。`--no-separate` 与该参数互斥，并忽略环境变量。
- 清单无效、已存在文件的摘要不符、进程失败或音频不合格都停止。不会从录音所在目录搜索脚本。分步执行时，直接给 worker 传 `--guitar-plugin` 或 `--prefer-guitar-plugin`。

在仓库外建立 `plugin.json`。以下是结构示意，摘要占位符需替换为已独立核实的 64 位小写十六进制 SHA-256。相对路径从配置目录解析。省略 `python` 会使用 audio-core 的解释器。`assets` 按传参顺序列出权重和配置等资源，无额外文件时用空列表。

```json
{
  "version": 1,
  "stems": ["bass", "drums", "other", "vocals", "guitar", "piano"],
  "python": "venv/bin/python",
  "entry": {"path": "adapter.py", "sha256": "<adapter-sha256>"},
  "assets": [{"path": "model.bin", "sha256": "<model-sha256>"}]
}
```

进程接口为 `python -I -B adapter.py --input INPUT --output OUTPUT --device cpu|cuda [--asset FILE ...]`。路径均以参数传递，工作目录是独立临时目录。适配器应自行核对六轨模型的标签顺序，只把吉他写到指定输出路径。保留输入的 44100 Hz、立体声、采样帧数和零点，不得裁剪静音或增加前置延迟。返回常规 WAV 文件，建议浮点格式。程序拒绝非有限值、静音、符号链接及长度或格式不符的结果。等长的微小时移仍需使用者核对。

外部进程退出后才加载 Demucs。分轨插件产生的鼓声和其他文件都不会交给后续分析。核查 `out/pipeline_manifest.json` 中的 `models.guitar`，确认实际后端及外部脚本、资源和吉他输出摘要。保持插件独立于技能仓库，勿把私人配置或未经许可的权重提交到版本库。

### 分步执行与职责

下面三步与普通 `run` 共用入口。宿主负责所有 FFmpeg 和 Node 调用，分析进程用 SoundFile 读写 WAV/FLAC。只有最后一步成功且生成完整清单，才进入交付复核。

```sh
python3 -m scripts.audio_to_gp8 prepare ../recording.wav ../split-run
"$CORE" -m scripts.audio_to_gp8.worker --job ../split-run \
  --basic-python "$BASIC" --checkpoints "$MODELS" --device cpu
python3 -m scripts.audio_to_gp8 finish ../split-run
```

工作进程只使用显式指定的根目录和已挂载的 `input`、`work`、`out`。用 `--verify-only` 可在不加载模型的情况下检查挂载、PCM 和哈希。宿主 `finish` 复核代码、输入及嵌入伴奏指纹。工作目录只用于本次任务，不能把他人提供的任务目录当可信输入。

## 从分析到成品

1. Beat This! final0 读取原混音和可用的 Demucs 鼓轨。比较半速、原速、倍速与相位，检查弱起、局部拍号、长窗稳定性和淡出。独奏模式只使用输入录音。无法建立可靠小节网格时停止。
2. 全程使用同一吉他输入，各运行一次 5 ms torchcrepe full 和 Basic Pitch ONNX。吉他与鼓的瞬态分别提供整曲和局部三分相位证据。持续的三连音或 shuffle 无需先达到速弹密度。结合短音密度、反拍位置和持续弯音保护，在主旋律解码前逐拍选择 3、4、6 或 8 等分。明确三分网格或非整拍弱起沿用原时钟。高密度复合拍先通过谐波和单调起音约束定位音头。演奏法、和弦与多吉他声部在同一流程生成。混合细分精确映射到每四分音符 24 格，鼓音的起止与谱面切分始终保留原节奏网格。检查 `analysis.adaptation.subdivision` 的逐拍决策和证据。
3. 吉他主线与贝斯用 Viterbi 选择弦、品和左手位置。伴奏吉他在同时发音的可行弦组中选路径。按标准调弦检查吉他 0–24 品、贝斯 0–22 品，低音需要时启用五弦贝斯。无法实现的连奏标志可撤销，无合法弦品的音组会停止编译。电钢琴用标准谱，鼓用轨内发音索引。根据证据增减伴奏轨。
4. 编译器按小节帧差写四分音符速度和 SyncPoint，用 `gpsv_views.py` 建视图，通过 `gp8_validate.py` 调用 `gp8_instruments.py`。从实际 GPIF 回读音符、连线与曲线，再独立合成试听右声道。宿主通过 alphaTab 逐拍核对时值、实音、弦品、延音起止及逐轨起音数，遇到警告、零音高或差异即停止，用 `audition_check.py` 检查时长、活动、相关性与削波。
5. 推理固定 Python、NumPy、PyTorch、ONNX 和试听种子，记录实际后端和版本。相同事件、设置和伴奏可确定性重编译。不同驱动、硬件和模型运行可能出现浮点差异。

| `out/` 文件 | 用法 |
|---|---|
| `draft.gp` | 可编辑初稿，包含录音，交付前核对授权 |
| `timeline.json` | 每小节起始帧、末端边界、速度、拍号及弱起。秒数为帧号除以 44100 |
| `uncertain_regions.json` | `first_bar` 从 1 起算，`start_s`、`end_s` 定位，`reasons` 记录复核原因。支持度只衡量信号一致性 |
| `guitar_events.json` | 从 GPIF 读回并合并延音的吉他事件，供盲听时对照两份乐句 |
| `audition.flac` | 左侧原音，右侧按 GPIF 重合成。先听强拍，再听音头、延音和放弦 |
| `pipeline_manifest.json` | 代码与输入哈希、参数、实际后端、拍速候选、各轨起音、读回和验收结果 |

### GP8 音色与试听

主音使用过载电吉他，节奏轨使用清音电吉他。其余声部使用电钢琴、电贝斯与原厂套鼓。初稿把轨道音源设为 RSE，保留对应 MIDI 程序号和鼓组通道。只写入音色标识与效果参数，采样来自播放器本机安装的 GP8 Standard Soundbank。缺少音色库时可在 GP8 内切回 MIDI。录音轨保留全部原始音频，调低了默认推子，便于听清乐器。

单独核验 RSE 时，在 GP8 中选择文件 → 导出 → 音频 → WAV，启用每轨一个文件，关闭节拍器、预备拍和归一化。将 Audio Track 单列，核对有音符的各乐器文件都有信号且未削波。`audition.flac` 的右声道由脚本合成，不能用于证明桌面端音色库已发声。

交付前用 GP8 打开实际交付文件，确认总谱、吉他 TAB、音频波形和第一个同步点的速度。把副本另存后核对键盘延音与实际音高。结构检查和 alphaTab 不能取代桌面端验收，未实测时请注明。程序化导出使用 ZIP 版本 `7.0`，音频路径保留 CDATA，时间轴按 `(FrameOffset − FramePadding) / 44100` 回读。详见[实机排错记录](gp8-pitfalls.md)。

程序接口 `compile_score(meta, parts, backing, destination, chords)` 接收网格字典、按声部命名的事件列表、MP3 字节、新 GP 路径和可选的格点到和弦名映射。事件用整数半开区间 `[a,b)`、实音 MIDI 列表 `p` 和力度 `vel`。同轨同时发声合并为一组。完整输入范例见[合成编译测试](../tests/test_audio_to_gp8.py)。

## 离线盲听

用装有 NumPy 的解释器和宿主 FFmpeg 生成卡片。推荐对照两份同时间轴的吉他事件表。第二份可来自另一次转谱或人工修订。

```sh
"$CORE" -m scripts.audio_to_gp8 cards ../take ../alternate/out/guitar_events.json ../review --limit 8
```

首份默认读取 `../take/out/guitar_events.json`，旧任务可用 `--events ../first.json` 指定。两份 JSON 各含 `events` 数组，每个起音包含 `onset_sec`、`offset_sec`（原录音绝对秒）、`sounding_pitch`（实音 MIDI）、`string`（高音弦为 1）、`fret`，可附 `track_id`、`voice`、`articulation` 与 `pitch_curve`（绝对秒和相对音分组成的点列）。先合并延音。默认分轨为 `work/stems/guitar.wav`，可用 `--stem ../guitar.wav` 指定独立分轨。

每个复核区间最多选择一对起音相近、音高、时值或技巧有差异的事件。题数允许且两份谱存在一致位置时，混入 1–2 道抽查题。每题独立随机分配 A/B。两边使用同一拨弦器和相同的前后音符，仅更换橙框内的目标音。通常截取 2.5–4 秒，长音或休止处保留真实间隔，速弹保留密集的音符。合成主要演示音高、时间、弯音曲线和部分发音变化，不能复原所有演奏音色。

只有备选音频时也可以运行以下命令。若备选文件是左右对照试听，加 `--right` 只取右声道。这时保留两份原有合成音频，目标为整段复核区间，音高与 TAB 是单声部估计。和弦、多声部与持续弯音可能导致误判。缺少独立分轨时分轨按钮不可用。

```sh
"$CORE" -m scripts.audio_to_gp8 cards ../take ../alternate.wav ../audio-review --limit 8
```

双击 `review.html`，戴耳机切听原曲、分轨、纯 A、纯 B、左原曲右 A 或左原曲右 B。各路按综合响度匹配。100%、75%、50% 均预制保调音频。灰点为估计基频，橙色徽章标出待判品号。点图跳听，或只循环目标前后各 0.5 秒。全部投票后锁定并导出 JSON，再载入保管人单独保存的 `private.json` 揭晓版本。只向获授权的评委提供 HTML，页面内嵌真实录音，勿上传公共仓库。

投票沿用 `id` 和 `votes` 数组。选 A、选 B、两者都对、两者都错、无法判断依次对应 `A`、`B`、`both_right`、`both_wrong`、`unsure`。密钥的 `draft` 映射从 1 起算。`cards.reveal(key, ballot)` 可读旧票，旧的「相同」保留为 `equal`，不计作两者都对。

## 能力与人工复核

历史 11 首分为开发 3 首、验证 5 首和冻结留出 3 首。前 8 首的统一版结果含开卷后的同缓存回归。最后 3 首是当时独立留出的样本，均来自同一曲集。该组宏平均节拍 F1 为 98.48%，首拍 F1 为 65.71%，50 ms 起音窗实音 F1 为 41.89%，加时值后为 23.45%。这些是旧版历史结果。当前版本在原有素材上做过同源回归，未新增独立盲测。合成测试只验证工程行为。不能据此推断其他风格的准确率或保证出版级零误音。

| 先听哪里 | 如何复核 |
|---|---|
| 慢板、半拍感、弱起 | 用前奏和中段两个独立重音核对小节第 1 拍，检查第 3 拍错当首拍以及全曲整拍偏移 |
| 小于 100 ms 的极速连音、十六分摇摆 | 慢放对照拨弦与音头，分开确认三连、直拍和后置反拍 |
| 密集三连音与复合拍 | 看到 `triplet_bends_and_legato` 时，核对独立拨弦、推弦回落和击勾。音头定位改善时，连续动作仍可能被拆开 |
| 掌根闷音、跨弦延音、双音异幅摇把 | 逐弦核对闷音、重击和弯音回位。整拍摇把与逐弦推弦可能互相混淆 |
| 弱低频、尼龙弦长延音、第二吉他与电钢琴 | 查低音八度、声部串音、漏轨、长音误截及尾奏被提前裁掉 |
| 宽音程泛音滑音、换把与装饰音 | 区分实音、分音及触弦位置。合法弦品仍可能与原演奏相差很大 |

保存修订副本，重跑严格体检，在 GP8 桌面端确认打开、声音路由、速度、连线与视图。听辨结果和实机验收状态分开报告。
