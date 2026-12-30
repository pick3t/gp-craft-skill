---
name: gp-craft-skill
description: >-
  Create, repair, validate and publish Guitar Pro 8 (.gp) scores from scan/photo PDFs,
  tablature, existing GPIF or audio-only recordings (Audio-to-GP8 / 听音扒带、纯音频转谱), including multi-instrument scores with bass, drums and keyboards. Use for 照片转谱、乐谱校对、音频嵌入与逐小节对轨、
  反复展开、和弦名不显示、Voice 2 或分轨伴奏、alphaTab 离线排谱、多版本标注对照与制谱验收后的回收站清理。
  For pure fretboard analysis or improvisation coaching, use a music teaching skill instead.
---

# GP Craft · Guitar Pro 8 制谱

按用户要的成品选择模式，可组合。只读对应的[操作步骤](references/workflows.md)和相关的[实机排错记录](references/gp8-pitfalls.md)。已有成品报错时，先体检，再做最小修复。

| 任务 | 工作路线 | 重点复核 |
|---|---|---|
| Mode 1 · 扫描件、照片 PDF 转谱 | 高清裁行 → 文本 DSL → 确定性编译 GP8 → 原图与 alphaTab 逐行对照 | 五线谱与 TAB 独立验音、精确拍值、反复路径、疑点清单。见坑 1、6 |
| Mode 2 · 原曲内嵌、逐小节对轨 | 整理播放顺序 → 线性深拷贝 → 信号对齐 → 写入录音与同步点 → 左原曲右合成试听 | 首拍偏移、接缝、速度单位、尾音。见坑 1、2、6 |
| Mode 3 · 和弦名、封闭指型 | 先在目标谱表 Voice 1 挂名 → 同音色用 Voice 2，分音色用 Track 2 → 逐音复核 | 和弦名与指型分开验收、延音无重击。见坑 3–6 |
| Mode 4 · 排谱、标注对照 | 对齐版本坐标 → alphaTab 渲染 → preview.pdf，交互校样按需生成 | 页边、碰撞、分歧标注、断网可用。见坑 6 |
| Mode 5 · 纯音频听音扒带（Audio-to-GP8） | [匿名 PCM → 分轨与拍点 → 逐拍细分、演奏法与指法 → 可编辑 GP8 初稿](references/audio-transcription.md) | 先查首拍、半速与倍速，再听短音、技巧和声部归属。按 `uncertain_regions.json` 逐段复核 |

## 共同约定

- 先确定用户最后编辑过的底稿并记哈希。原件只读，默认输出新副本。明确要求覆盖时先备份，验收通过后再核对底稿哈希并原子替换。工作文件放任务目录，远端素材源只读。
- 分开记录原谱事实、演奏编配、推定与存疑。不要重新编译用户整份谱来修一个局部标记。优先保留未改 XML 片段、CDATA、样式、音轨与资源字节。
- 使用下方只读体检脚本检查输入与成品。转谱仍需看图验音，对轨仍需听辨，原生专有功能仍需 GP8 复核。报告交付路径、实际测试、未验证项及关键小节，避免把操作日志当作答复。
- 需要 5Zone 时才联动同级 `5zone-skill` 的规则和 `scripts/zone_map.py`。缺少该技能时照常按和声、调弦和声部连接编配，勿虚构 Zone 归属。
- 多乐器先查[坑 7、8](references/gp8-pitfalls.md#坑-7--错误乐器类型导致打开崩溃错误-tab-显示产生异常品号)。按[多乐器视图和试听检查](references/workflows.md#多乐器视图和试听检查)核对乐器类型、轨内发音与音色、通道和各视图。使用 `scripts/gpsv_views.py` 重建副本，交付前对成品运行严格体检。

## 成品和验收

- Mode 1–4 单曲正式成品只含最终 `<Song>.gp`、有伴奏时的 `comping.pdf`、排谱时的 `preview.pdf`，以及**当存在原谱冲突或存疑时的独立 `discrepancies.md`**（便于用户逐条对照）。Mode 1/2 默认交 GP，Mode 3 编配实音时加伴奏分谱，Mode 4 交全谱预览。多模式保留最后一版。指板 HTML/PDF 属于 5Zone，联动时一并保护。
- Mode 5 在技能根目录用 `python3 -m scripts.audio_to_gp8` 启动，先按[音频工作流](references/audio-transcription.md)检查后端。默认用 `htdemucs_6s`。仅在用户配置可信的本地[吉他插件](references/audio-transcription.md#可选吉他分轨插件)时接入它的吉他轨，Beat This! 始终用原混音和可用的 Demucs 鼓轨。单次解码逐拍选择 3/4/6/8 等分，鼓谱独立切分。遇到密集三连音，重点复听推弦、击勾与重拨。初稿默认使用 GP8 原厂 RSE，保留 MIDI 音色号。实机检查时将录音与乐器分开试听，见[音源检查](references/gp8-pitfalls.md#坑-9--rse-音轨静音)。交付 `draft.gp`、`timeline.json` 与 `uncertain_regions.json`。保留校验清单与左右声道试听供复核。不得宣称自动达到出版质量，结构合格仍须听辨和 GP8 实机确认。
- comparison.pdf、裁图、渲染图、试听、DSL、构建脚本、日志与过程笔记均为过程文件。Mode 1–4 存在原谱冲突、候选读法或推定指法时，**单独输出 `discrepancies.md`**（含原页、谱行、原→线性小节、拍位、TAB/五线谱/录音依据与采用结论），并在交付回复中摘要列出；无存疑则不生成空文件。依据用户最新 GP 修错，避免用旧 DSL 整体覆盖手改。
- 多曲目专辑/总谱 PDF 采用两层目录：`_album_shared/`（只读总谱、无损页图 `pages/`、`pages.json` 哈希与 `album_index.json/md`）与单曲独立目录。`_album_shared/` 绝不进入任何单曲清理清单。
- **等用户在 GP8 实机确认无误后**，再按[交付和回收站流程](references/workflows.md#交付和回收站)用 [finalize.py](scripts/finalize.py) 清理。验收前只登记和预演。只允许通过 `gio trash` 处理本任务清单中的未变项，禁止对目录按白名单取反清空，原件和未知文件不碰。
- 结构体检与清单工具只需 Python 3.9+ 标准库，移入回收站需 GIO。拆图用 Poppler，对轨与试听用 ffprobe、ffmpeg。排谱和读回用 Node.js 18+。在技能根目录运行 `npm run setup` 拉取渲染依赖与 Chromium，`npm run check` 离线实测。各模式见[依赖](references/workflows.md#依赖)。

## 体检入口

在本技能根目录执行，或用脚本绝对路径。只需 Python 3.9+ 标准库。

```sh
python3 scripts/gp8_validate.py input.gp edited.gp
python3 scripts/gp8_validate.py --strict --linear --expect-chords 24 delivery.gp
python3 scripts/gp8_validate.py --json --audio-seconds 120 practice.gp
```

第二行仅示范应有 24 处标名的逐小节对轨版，按源谱改数量。刚深拷贝展开时加 `--independent`。GP8 再保存后可能复用相同对象，常规检查只要求定义 ID 唯一。选项与错误码见[工作流的体检说明](references/workflows.md#体检说明)。

## 维护约定

普通制谱只在项目目录工作。维护技能时，在技能根目录运行 `python3 -m unittest`（完整测试需 FFmpeg、Node 依赖和 audio-core，Linux 隔离另需 bubblewrap）、`npm run check` 和可用的 skill-creator `quick_validate.py`。只暂存审过的通用文档和源码，检查暂存差异。发布前执行 `python3 scripts/audit_public.py --exclude-file 私有排除词表路径`，词表在仓库外按行列出需排除的用户名、乐手、专辑和曲名。禁止推送素材、用户文件、凭据或个人路径。仅在获授权发布时核对目标仓库和分支，推送后比对本地与远端 SHA。仓库不符、权限失效或推送冲突时保留本地改动并报告，不强推。
