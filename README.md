# gp-craft-skill

**让扫描谱变成能改、能跟原曲练、能逐小节复核的 Guitar Pro 8 工程。**

这是一套给吉他手和 AI Agent 共用的制谱流程。吉他手可以从一行模糊的 TAB 开始，拿五线谱和录音交叉核对。开发者可以直接用随附的 Python 工具，检查 GPIF 结构、重建分谱视图、验收左右声道试听文件。

[快速上手](#快速上手) · [操作手册](references/workflows.md) · [GP8 实机排错](references/gp8-pitfalls.md) · [English](#english)

## 四种模式，可自由组合

| 我手里有… | 工作流 | 怎么判断做对了 |
| --- | --- | --- |
| ① 扫描件、照片或图片 PDF | 逐行裁图，分别读五线谱和 TAB，记录弦品、时值、技巧，编译成可编辑的 GP8 | 对照原图和重排谱逐音检查。存疑处单列页码、小节、证据与取舍 |
| ② 谱和原曲录音 | 按实际演奏展开反复与跳转，内嵌音频，逐小节写同步点 | 保留部分音头独立测偏差。左耳原曲、右耳制谱合成，听接缝与尾音 |
| ③ 缺和弦名或伴奏的旋律谱 | 在 Voice 1 挂原生和弦名，用 Voice 2 或独立轨写伴奏 | 分开核对和弦显示和实际发声，检查延音是否误触发 |
| ④ 需要排版、版本对照或归档的成谱 | alphaTab 离线排谱，输出预览，核对标注后按清单清理 | 检查跨行、碰撞、页边和分谱。先预演，实机验收后才移至回收站 |

## 快速上手

把仓库克隆到本地。使用支持 Agent Skills 的客户端时，将整个目录放入其技能发现目录，保留 [SKILL.md](SKILL.md) 与相邻文件的相对位置。**谱件、录音、产物另放在仓库外的工作目录。**

```sh
git clone https://github.com/pick3t/gp-craft-skill.git
cd gp-craft-skill
python3 -m unittest discover -s tests -v
```

结构检查与视图重建只需 Python 3.9+ 标准库。按需安装 Poppler（拆页）、FFmpeg（对轨与试听）、GIO（回收站）。排谱另需 Node.js 18+、npm 和中文字体，系统包见[依赖清单](references/workflows.md#依赖)。

```sh
npm run setup   # 首次联网安装 alphaTab、Playwright 和 Chromium
npm run check   # 离线加载 alphaTab，用 Chromium 实际生成一份测试 PDF
```

**给 Agent 的第一条任务**可以从四小节开始：

> 用 $gp-craft-skill 读取我提供的扫描谱和录音。先做第一行四小节，保留原件。把五线谱与 TAB 对不上的地方标出来，给我一份可编辑 GP8 和逐行对照，等我确认再展开反复和对轨。

识谱、编译与拍点判断由 Agent 根据具体曲目完成。下列工具各自解决一个验收问题，不能单独把任意 PDF 一键转完。

## 命令行工具

在仓库根目录运行。示例中的 `../song` 是自备项目，按实际文件名替换。各脚本都支持 `--help`。

```sh
# 只读体检。对已展开且每小节有同步点的版本加 --linear
python3 scripts/gp8_validate.py ../song/input.gp
python3 scripts/gp8_validate.py --strict --linear --json ../song/delivery.gp

# 从现有 GP 重建总谱、分谱视图，写到新文件
python3 scripts/gpsv_views.py ../song/input.gp -o ../song/views.gp

# 检查左右声道峰值、削波与逐小节活动，需 FFmpeg
python3 scripts/audition_check.py ../song/audition.flac --sync-csv ../song/sync.csv

# 只登记本次创建的过程文件，清单放在曲目目录外，再预演
python3 scripts/finalize.py ../song/delivery.gp --manifest ../song-check.json --record proof/row.png
python3 scripts/finalize.py ../song/delivery.gp --manifest ../song-check.json --dry-run
```

有预览、伴奏或差异记录时，登记与预演应传入相同的保护选项。仅在 GP8 实机确认后才考虑执行清理，详见[交付和回收站](references/workflows.md#交付和回收站)。

## 11 首实战，11 次迭代

在一套 **86 页**的扫描曲集上，从 [f245f47](https://github.com/pick3t/gp-craft-skill/commit/f245f47) 到 [1d9c9c7](https://github.com/pick3t/gp-craft-skill/commit/1d9c9c7) 连续 11 次提交，逐步补全了分谱视图、摇把回位、跨行连音、反复框相位、摇摆节奏留出验证等规则。具体判断方法收在[排错记录](references/gp8-pitfalls.md)。

| 复核项 | 本次结果 | 统计口径 |
| --- | ---: | --- |
| 小节 | 1,292 → **1,575** | 原谱编号与播放顺序映射 → GPIF 的线性 MasterBar |
| 音符 | **17,677** | 成品 GPIF 的 Notes/Note，含各声部 |
| 原生和弦标名 | **1,664** | Voice 1 挂名次数，重复出现也计数 |
| 严格结构体检 | **11/11** | **0 ERROR / 0 WARN** |

复核使用 `--strict --linear --independent`，并逐曲核对小节数。一首 12/8 高速曲按四分音符计速，实测最高 393.877 QPM，按该曲验收设置加 `--max-bpm 400`，其余沿用默认范围。结构通过只说明所检查的约束成立，音高、技法与听感仍需回看原图、试听和 GP8 实机复核。

## 授权与素材

[MIT](LICENSE) 适用于本仓库的通用技能、工具和工作流文档。仓库不含商业曲谱、扫描页、GP 成品或录音。请自备合法获取且有权使用的本地 PDF 和音频。素材与衍生成品的传播权限需另行确认。

## English

An Agent Skill for editable Guitar Pro 8 transcription from scanned pages, bar-by-bar audio sync, native chord labels and accompaniment, and offline alphaTab proofing. Start with [SKILL.md](SKILL.md) or run the Python tools directly. Python 3.9+ covers structural validation and score views. For rendering, use Node.js 18+, then `npm run setup` and `npm run check`. Bring your own authorized scores and recordings. No music assets are distributed here.
