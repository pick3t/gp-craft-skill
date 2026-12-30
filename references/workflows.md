# 五种工作流

每次只取相关章节。已有用户修订稿优先，模板仅参考结构。任务目录可分为 `src/`、`crops/`、`score/`、`proof/`、`out/`。以页码、谱行、原小节、遍次、线性小节、拍位串起各步。重做任一步先确认底稿哈希。

## Mode 1 · 照片或扫描 PDF 转 GP8

1. **建索引（含整本曲集共享层）。** 若输入为多曲目专辑/曲集 PDF，先在专辑共享目录 `_album_shared/` 一次性保存只读 PDF 副本与 SHA-256、无损提取全书原始内嵌页图至 `_album_shared/pages/`（配 `pages.json` 逐页尺寸与哈希），并生成 `album_index.json` / `album_index.md`（登记每曲 PDF 起止页、印刷起止页、页码跳号/缺页说明、目录顺序、曲首拍号/速度/调弦备注）。单曲目录直接读取共享页图，且 `_album_shared/` 严禁纳入单曲清理清单。单曲开工前统计全部页、谱行、小节、反复与跳房子，**以及跨段引用（`w/Fig. A`、`simile`、`tacet`）与替换框（`Fill 1` 等）的逐轨起止范围、段落遍次、结尾遍次及和弦去重规则（引用段已有本段明印和弦时不重复挂名）**，确定弱起、反复前不满小节、变拍、调弦、变调夹、记谱移调和 8va。印刷速度先按[坑 1](gp8-pitfalls.md#坑-1--22速度单位与半速错印)自检。
2. **拆页与裁切。** 矢量页以 400–600 dpi 起步，照片优先提取原始内嵌图。留原图与去斜、透视校正版。每行同时保留和弦、五线谱、TAB、下方技巧和两端小节线。反光或拥挤处再裁 2–4 小节，边沿与相邻裁片重叠。提高 DPI 无法恢复照片中已丢失的细节。
3. **先录中间层。** 用 UTF-8 文本，每行一小节，每个事件含声部、起点、时值、音组或休止、技巧和证据坐标。下例为自建 DSL 示意，单位是四分音符，弦号 1 为最高弦。
   ```text
   p01.s02 m005 meter=4/4 key=C v1 | 0+1 rest | 1+1 2:1 | 2+2 1:3 tie-out
   p01.s02 m005 names | 0 C | 2 G
   ```
   用有理数写起点与长度，三连八分音符各占 1/3 拍。装饰音记录依附关系与拍前或拍内，不另占书写拍。另存五线谱独立读出的音名、八度、临时记号和模糊候选。可疑位置记录页、行、小节、拍位、弦、候选值及裁片，回看后修 DSL。
4. **逐音双读。** 从调号、临时升降、还原与跨缝延音独立读出五线谱音高，再换算至实音。标准调弦 6→1 MIDI 空弦为 40、45、50、55、59、64。按实际调弦、局部 capo 与品号换算，避免重复移调。先对起音，再核推弦目标、滑音方向、人工泛音三重信息（按弦基音、触点品位、实响音高，结合五线谱菱形符头与录音频谱防 TAB 串弦错位）。跨行延音须做弦位、品号、实音三重核对（有反复/回跳时分别核对两遍录音）。闷音单查弦品和技法。比对每个同时发声的音组，勿把同一份 TAB 生成的音高当作独立证据。分解和弦持续共鸣、交错进入后合入同一节奏柱时，优先用 `LetRing` + 逐弦 `Tie` 留在 Voice 1，仅在原谱明确存在独立符干与独立声部时值时才增设 Voice 2；先奏单音跨过其他弦新增双音再延入次小节时，通过 MIDI 回读确认被延音弦零重拨。遇到“双弦同时推起、次弦延后拨响”类脚注时，用逐弦 MIDI 起音时刻与禁止起音区间断言核验，勿用额外声部提前触发未拨响的弦。
5. **编译。** 在工作目录保留 DSL 与构建脚本至用户实机验收。每次按固定顺序分配 ID，复用相同节奏，引用清晰。处理 GPIF String 从最低弦 0 起算。核对调弦、拍号、速度单位、段落、和弦、休止、附点、连音、Tie、H/P、Slide、Bend、Vibrato、Dead 与 Palm Mute；曲中存在音色切换自动化时，在 MIDI 回读中核验双通道 Program Change 实际生效位置。模板仅沿用必要结构，清除无关轨、引用、音频及个人元数据。固定输出顺序、ZIP 时间戳和可重复的资源 ID，重复构建比对。
6. **验收。** 每声部用分数累加到小节边界。装饰音按独立的回放时间验证。按谱行制作上原图、下成品的对照册，保留映射，逐行查数字、连线和升降号。确认页、行、小节与和弦总数齐全，跑体检；若有原谱冲突、时值缺漏、跨行延音歧义或推定指法，单独输出 `discrepancies.md` 便于用户逐条对照，并在回复中摘要列出。只交用户授权的产物。

## Mode 2 · 内嵌原曲与逐小节同步

1. **先建播放地图。** 记录原始谱与音频哈希，确认录音版本、引子、反复次数、尾奏一致。按[坑 2](gp8-pitfalls.md#坑-2--反复起点突然卡慢)展开再写同步，刚展开时加 `--independent` 查独立引用。与未展开谱按实际播放次序比对音符开关和控制事件，检查旧跳转边界。
2. **准备音频。** 先用 ffprobe 核实采样率、声道、码率、长度。已有适用 MP3 可直接复用，避免重复有损转码。需要兼容版时用新文件，分析最终嵌入文件的解码波形，核实编码延迟与前置空白。
   ```sh
   ffprobe -v error -show_streams -show_format -of json input.flac
   ffmpeg -n -i input.flac -map 0:a:0 -vn -map_metadata -1 -ar 44100 -ac 2 -c:a libmp3lame -b:a 320k backing.mp3
   ```
3. **粗定位再细对齐。** 从读回的全曲 MIDI 构建实播时间线，计入延音、弯音、滑音和装饰音；含弱起小节或七/九/十连音等奇数连音组时，先交叉核验弱起与各小节绝对起点 tick，连音组及其紧随倚音须用有理数累计拍位后对绝对边界取整并断言小节终点精确闭合（如 4/4 为 3,840 tick，防止逐音取整漂移），**且将同一绝对拍位取整同步用于演奏时钟与 SVG 显示时钟**；对含倚音的完整事件流断言相邻起止连续并按书写槽位识别跨线延音，同时断言所有回放事件时长 > 0。摇摆律动曲目（八分摇摆或十六分摇摆）须同时校验记谱拍位与按摇摆单位计算的实际演奏时间线，并以**直拍与摇摆预测时刻的中点为共同搜索中心、对称窗口与同一实测峰**做公平的直拍/摇摆留出误差对比（防选样偏置）。音频提取起音包络、鼓点或低频脉冲、音区与 chroma。先用**跨段 MIDI 音高匹配**和明确乐句找首拍、段落与反复二遍的锚点，比较半拍、一拍及整小节偏移候选，防止多小节休止前的 1 拍倒数/强瞬态导致全曲错相。Halftime feel 曲目优先核验八分脉冲与第 3 拍重音，可将第 3 拍留作独立验收并交叉排除书面速度/录音速度/半速错判。用带速度约束的单调 DTW 融合音高、起音和节拍，在可靠瞬态附近毫秒级细化。弱起和长休止借相邻强锚点插值并标低置信度。不要把每个抢拍的吉他音头硬吸到拍线上。
4. **写入。** 用同版 GP8 原生样本核对 `Content/Assets/`、Assets/Asset 的 id 与 EmbeddedFilePath、BackingTrack 的 AssetId、Source、FramePadding 及 MasterTrack/Automations。避免写入个人源路径。每小节按实测首拍写一个点，核查 BPM、帧差、首拍偏移及尾部外推。保存同步表，含原小节、遍次、目标小节、首拍秒数、帧、速度与置信度。
5. **验收。** 运行 `--linear --strict`，读回包内音频比哈希。留一类拍点不参与拟合，在回读映射后对照真实瞬态，分别报节拍与**分轨/分乐器音头**有效样本数、绝对误差中位数、P95、最差位置及各段速度范围（半音邻音或混音遮蔽导致的异常值保留频谱复核证据，不据此硬挪整小节）。对未标明次数的 `Repeat and fade` 尾段，用前一遍及前两遍同拍位的归一化波形互相关（配错拍对照）核定末遍截止小节，并在 `discrepancies.md` 注明低信噪比推定边界。汇出左原曲单声道、右合成谱音的立体声试听（试听末小节长度以 GPIF 最后一个真实同步点加末小节实际拍数/速度计算，不采信 alphaTab 自动外推的虚拟终点），可仅在试听右侧叠加重拍，并用 `python3 scripts/audition_check.py audio/left-original_right-score.flac --frames-json analysis/frames.json --end-sec <末小节外推秒数> --max-right-tail-db -60` 校验零削波、双声道非静音及渐弱/谱末右声道静音截断。对存疑音高或高把位/泛音/摇把处补做关键音频谱抽检，首尾、长休止后、每处接缝和异常峰都要核查。低置信处回看波形并重算，不用固定 BPM 猜对齐。

## Mode 3 · 原生和弦与封闭指型

1. **还原标记。** 区分原谱标名、听辨推测、实际编配。按源小节和拍位映射到每次出现，统计标名次数与去重名称数。持续和弦可以换按法再起音，标名次数未必等于伴奏起音数。
2. **落点优先。** 用[坑 3、4](gp8-pitfalls.md#坑-3--有伴奏能渲染gp8-却没有和弦名)的原生写法在目标谱表第一声部定位。休止或延音中途切换时先拆分、校验回放，再挂名并用 `scripts/gpsv_views.py` 统一生成或重建总谱与各分谱的 `ScoreViews/*.gpsv`、`PartConfiguration` 与 `LayoutConfiguration`。每次检查共享对象和装饰音槽。
3. **选择指型。** 先定实际和弦性质、转位与不可省略的色彩音。需要 5Zone 时读取已安装的 `5zone-skill/references/realms-and-5zone.md`。若两技能同级，在本技能根目录运行下列示例并替换目标调。
   ```sh
   python3 ../5zone-skill/scripts/zone_map.py C --both --in-position
   python3 ../5zone-skill/scripts/zone_map.py --dorian F
   ```
   **先定曲目当前段落的大调坐标，再在当前大调的 Peace / Movement 5Zone 内找就近封闭指型。** Guide Chord 只作导航；**禁止把同一调内的顺阶和弦按孤立手型标成别的调的 Peace/Movement Zone**（例如在 C 大调里，不可把 `Dm7`/`Em7`/`Fmaj7` 标成 `F Peace` 或 `G Peace`；非当前调内和弦仅标「调外 / 借用」）。按实际弦调枚举 3–4 音封闭形，默认无空弦、最高与最低按品差 ≤4。每弦最多一个音，按实音最低音检查斜线低音，保留三或挂留、七与指定变化音。核对手指数、横按能否跨弦、消音和换把，不把跨度合格等同于可弹。沿整段优先保留共同音、邻近顶声部，惩罚大幅换把和与主旋律同时占用同弦。若需五音或省略，注明依据。
4. **写入伴奏。** 同轨用 Voice 2，分音色用独立 Track 2，见坑 5。每个切入口以 MP 起奏，延至下一个切换点，跨小节用 Tie，补足休止。指定独立音色时核对声音库、混音通道、分谱与轨道顺序。共用同弦的两条独立练习线须说明，勿称单人可同时弹完。
5. **验收。** 在工作区验算 6→1 弦品、实音、可选的 Zone 关系及省略音，表格仅供校验。按 `--expect-chords N` 对标名总数，逐拍与源标记表比对。程序另核实际弦品和指定低音。分别比较主奏、伴奏及合奏 MIDI，原音频、同步与未改动轨应保持不变。抽查两种视图与和弦密集处。

## Mode 4 · 出版排谱与多方标注

1. 固定本地 alphaTab 版本、谱表组合、页面宽高和字体。在 GPIF 与读回模型间建表，按源小节、遍次、轨、谱表、声部、拍位对齐不同版本。先统一移调、弱起和反复路径。标注另存结构化数据，保留作者、原文、置信度和分歧，禁止按截图像素猜同一音。
2. 优先遵循原系统布局，按内容密度调整每行小节和上下留白。**按全曲一次性渲染（`startBar=1`）再按 `firstMasterBarIndex` 截取各谱行**，避免 alphaTab 单独渲染跨行延音开头小节时抛出空引用（见[坑 6](gp8-pitfalls.md#坑-6--alphatab-通过桌面端仍异常)）；局部出现第二/三轨时可启用 `hideEmptyStaves` 与 `hideEmptyStavesInFirstSystem` 保持页面紧凑；**但弱起小节或引子休止叠加隐藏首系统空谱表时，须逐系统断言渲染小节号与线性映射一致，并单独检查首行速度标记、摇摆律动说明、弱起拍数与引子提示未丢失；统计连音组括号时按连音组首事件所属小节归属，避免跨小节倚音重复统计前一小节连音组，**并排除首行摇摆图例中的三连音示意数字 `3`**。完整收集渲染回调，校验小节范围无重无漏。用 SVG 文本和实际字体边界检查和弦、段落、8va、**相邻推弦标注（`½`、`full`、`1½`、`2½` 等）**、连线与 TAB 品号相撞——相邻推弦文字拥挤时水平微调防重叠并去重同坐标重复文本，**同时追加 SVG 路径/回落箭头端点与括号 TAB 品号字框的相交检测**，密集处缩短单行，避免整页缩成小字。对照图按同一小节范围排列，分歧用编号和图例，颜色以外另有形状或文字区分。
3. PDF 按系统分页，等待字体加载完再打印，防止页底截断、空白页与标题重叠。离线 HTML 优先内嵌 SVG、可合法分发的字体及本地交互代码，提供跳小节、切换标注层、显示差异和缩放。若需播放再本地打包获准的库与声音资源。对外来标题和注释做文本转义。断网从文件直接打开测试，勿依赖 CDN 或隐藏网络请求。
4. 抽查首、中、末页和密集小节。逐行核对标名和实际拍点，检查打印页码、移动端缩放及图层开关。交付时区分渲染校样与桌面实测。素材及输出不纳入技能仓库，第三方模块和浏览器放在依赖目录或可选缓存，离线校样按过程文件管理。

## Mode 5 · 纯音频听音扒带（Audio-to-GP8）

1. 只有录音时，按[专用手册](audio-transcription.md)准备独立模型环境和新任务目录。如果已经有谱且只需同步，走 Mode 2。宿主先做内存短音编解码检查、去标签与时间轴登记，推理入口只接收匿名输入。
2. 用 `python3 -m scripts.audio_to_gp8 run` 启动。主线、可选伴奏、乐器归属和技巧均为候选。节拍证据不足时保留失败日志，先核节拍，勿靠猜测补足小节。
3. 核查 `out/pipeline_manifest.json` 中的严格体检、各轨起音、alphaTab 和试听结果，再用 `out/uncertain_regions.json` 与 `out/timeline.json` 定位。先对开头和中段重拍，排除半拍感、倍速和整拍错位，再听密集段、弱音与尾奏。需要双版本试听时用 `cards`，映射单独保管。
4. 交付可编辑初稿，明确听辨和桌面 GP8 复核状态。修改后的版本单独保存并重新体检。保留用户手改，避免新推理覆盖旧稿。

## 多乐器视图和试听检查

从已有包重建时先读[坑 7、8](gp8-pitfalls.md#坑-7--错误乐器类型导致打开崩溃错误-tab-显示产生异常品号)，在新文件上复核。

```sh
python3 scripts/gpsv_views.py input.gp -o rebuilt.gp
python3 scripts/gp8_validate.py --strict --json rebuilt.gp
python3 scripts/audition_check.py audition.flac --json
```

- `build_views_from_gpif(xml)` 按轨序和物理谱表生成显示行。新建时可用调弦和弦品的弦乐轨默认双行，无弦品的电钢琴及鼓默认标准记谱。视图 ID 按 GPIF 声明顺序关联，兼容从 0 或 1 开始。旧包可无 GPSV，原生仅标题视图不做拍位比对。
- 重建优先保留合法显示选择、可见轨、所选视图、布局、样式与资源。显式 `--masks 3,1/2/1` 表示总谱双行吉他加单行键盘，两个分谱分别为纯 TAB 和五线谱。Python 调用传 `view_masks=[[3,1],[2],[1]]`。有明确证据时可用 `--max-bpm` 调整候选体检上限。只输出通过检查的新副本。重建会重新排系统并替换 GPSV，原文件中的手调位置需另行核对。特殊记谱可读时按掩码检查，遇到不支持重建的模式停止，保留源包。
- 试听检查以 ffprobe 的首条音频流为准，仅接受原始双声道。ffmpeg 解码同一流。默认每 100 ms 以 RMS ≥ −55 dBFS 判定活动，按实际帧数加权，两侧覆盖率各须达到 5%。全曲 Pearson 相关系数绝对值 ≥ 0.999、常量声道或削波会失败，能发现复制、缩放和反相同源。按素材调整 `--min-rms-db`、`--min-coverage` 与 `--max-correlation`，例如短暂独奏可按实际休止比例降低两侧共用的覆盖率下限。全曲相关性无法确认声道方向，另听左右声道并核查静音小节。

## 依赖

Python 3.9+ 标准库可直接读写 GPIF 和 ZIP、核验谱面、登记清单。按需安装外部工具。

| 模式 | 所需工具 |
|---|---|
| 1 扫描转谱 | Poppler 的 pdftoppm、pdfinfo（可选用已有的 PyMuPDF），Python，渲染对照另用 Mode 4 |
| 2 对轨 | ffprobe 核录音信息，ffmpeg 解码、转码和试听，Python 做时间线，alphaTab 独立读回。选用数值库时装在任务外的专用环境 |
| 3 伴奏 | Python 编配、验音和体检，alphaTab 读回，打印分谱同 Mode 4 |
| 4 排谱 | Node.js 18+、npm、package.json 内锁定的 @coderline/alphatab 与 playwright-core、Chromium 及本地中文字体 |
| 5 听音扒带 | Python 3.9+ 标准库负责指法与 GP8 编译。宿主 FFmpeg、ffprobe 和 Node 读回，推理按[可选分组](audio-transcription.md#准备依赖)安装 |

### 可选的本机配置示例

以下配置只作参考。标准安装不依赖共享缓存、指定操作系统、GPU、模型环境或其他技能。Debian / Ubuntu 可用 `sudo apt-get install poppler-utils ffmpeg libglib2.0-bin fonts-noto-cjk` 配备系统工具。技能根执行 `npm run setup` 安装 Node 包和 Chromium，已有依赖时直接 `npm run check`。需要共享缓存时可在已装 Node 的环境执行以下命令。

```sh
export GP_CRAFT_RENDER_CACHE="$HOME/.cache/gp-craft-render"
npm install --prefix "$GP_CRAFT_RENDER_CACHE" --save-exact @coderline/alphatab@1.9.0 playwright-core@1.57.0
"$GP_CRAFT_RENDER_CACHE/node_modules/.bin/playwright-core" install chromium
npm run check
```

排谱脚本从本技能的 `scripts/render_deps.cjs` 绝对路径 require 出 `{alphaTab, chromium, executablePath}`。优先使用技能目录安装的包。仅在显式设置 GP_CRAFT_RENDER_CACHE 时将指定目录作为额外查找位置。优先用 CHROMIUM 指定浏览器，其次检查 Playwright 和系统路径。公共缓存、依赖目录和用户素材不入库、不进入单曲清理清单。缺少运行环境时说明缺哪一步，不拿旧 PDF 充当新成品。

## 交付和回收站

1. 一个曲目一个交付目录。Mode 1/2 导出唯一终版 `<Song>.gp`，Mode 3 有实音伴奏时加 `comping.pdf`，Mode 4 生成 `preview.pdf`，**存在原谱冲突或存疑时加 `discrepancies.md`**（清理时用 `--discrepancies` 保护）。合并模式时使用同一终版的渲染结果。验证伴奏分谱、全谱页数及末小节。比较册、扫描裁片、试听、脚本、DSL、一般过程 JSON、过程笔记均在工作区暂存。Mode 5 的时间轴、复核清单及仍在使用的验收文件不得登记为清理项；整本曲集共享的 `_album_shared/` 留在曲集层级，绝不纳入单曲清单。
2. 联动 5Zone 只传 GP。主谱表 Voice 1 原生标名，Voice 2 或独立轨写出真实弦品、时值与 Tie。核对调弦、调号及段落位置，标名和起音独立计数。若没有调号变更但确有转调，向下游交代分段起点。5Zone 成品另用 `--atlas 前缀` 保护。
3. 从任务开始记录自己创建的相对路径，核定来源后只登记这些路径。不要靠清单生成时扫描整个项目反推归属。用户输入、手改底稿、未知文件、共享缓存和其他任务产物均不登记。目录和每个后代须分别列明，未登记的父目录不随文件移走。刷新旧回执时先核对原登记项，新增的备份、实机证据等未登记文件连同包含它们的目录本身留在清单外。用新清单执行登记和预演，复核差异后再替换旧回执。脚本拒绝路径中含 `_album_shared` 的登记项。清单使用任务目录外的独立新路径，记录根目录、成品和过程文件 SHA-256，禁止用不可信清单。
4. 以下例子从技能根运行。根据实际模式去掉不存在的选项。可附加 `--linear`、`--independent`、`--expect-bars N`、`--expect-chords N`、`--expect-attacks N`、`--min-bpm A`、`--max-bpm B`、`--audio-seconds S`、`--discrepancies`。合法高速或附点高 QPM 曲目（如 `12/8 ♩.=260` 即 390 QPM）通过 `--max-bpm` 透传至体检器。校验包括 GP 严格体检、PDF 首尾与 HTML/Markdown 完整性、全部清单哈希，视觉和 GP8 实机检查仍须完成。

```sh
set -- "/work/song/Song.gp" --preview --comping --manifest "/work/receipts/song.json"
python3 scripts/finalize.py "$@" --record proof proof/comparison.pdf transcription.txt
python3 scripts/finalize.py "$@" --dry-run
# 仅在用户已明确确认 GP8 实机验收后执行
python3 scripts/finalize.py "$@" --apply --gp8-confirmed
```

5. 默认只预演。无清单、成品缺失或发生变化、未知子项、链接、挂载点、越界路径均停止。正式操作逐项执行 `gio trash`，不可用时停止，无永久删除兜底。若中途失败，列出已移动项和剩余项，保留原清单供核对。完成后复查成品及原件，清单本身也用回收站处置。区分目录缩减和磁盘释放，禁止清空系统回收站。

## 体检说明

`python3 scripts/gp8_validate.py [选项] 文件.gp ...` 只读本地 ZIP，不解包落盘。默认返回 0 表示无硬错误，1 表示至少一份失败，2 表示命令行错误。WARN 保留未证实项，`--strict` 把警告也视为失败。每类列举前 3 个位置，`--json` 返回数组，含计数、示例及摘要。beat# 为从 1 起的书写槽号，含装饰音，不能直接当作第几拍。

| 选项或诊断 | 用法与边界 |
|---|---|
| ZIP_VERSION、PART_CONFIG_MISSING | ZIP 根成员 VERSION 必须为三个字节 `7.0`，有分谱视图须保留匹配的 PartConfiguration |
| AUDIO_PATH_CDATA、SYNC_ORIGIN | 本地录音的 EmbeddedFilePath 须写入 CDATA。线性同步的第一小节起点为帧 0，用 FramePadding 表达前奏 |
| PIANO_NOTE_ORDER | 电钢琴有显式 MIDI 时先写 InstrumentArticulation，再写音符 Properties，核查另存后的延音 |
| INVALID_ID、BROKEN_REF、DURATION | 按对象类别检查定义及引用，逐轨逐声部用有理数验拍。-1 空槽不计，单独全休止按拍号，标明的弱起按实长，自由拍不强制满拍 |
| `--independent` | 在展开构建后检查共享引用，编辑器再存可能合并相同对象 |
| `--expect-bars N`、`--expect-attacks N` | 核书写小节数及伴奏起音。默认 `--comping-track 0 --comping-voice 2`，独立第二轨用 `--comping-track 1 --comping-voice 1`。在首个谱表按有实际品号的新起音 Beat 计，排除装饰音、闷音、斜杠和纯延音 |
| `--expect-chords N` | 比的是书写位置出现次数。CHORD_VOICE、CHORD_CDATA、DIAGRAM_REF、GPSV_MISSING 分别核声部、词法、图表和坐标。每个已填充视图单独检查缺失或多余名称。GPSV_UNKNOWN 表示未知编码 |
| GP8_UNSAFE_INSTRUMENT_TYPE、SOUND_REF | 拦截 GP8 的 `piano` 和无法解析到本轨 Sounds 的 Path、Name、Role 组合。允许空 Name 和纯 MIDI。未知乐器类型给 WARN |
| RSE_SOUND_MISSING、RSE_MIDI_PATH、RSE_PATCH_UNVERIFIED | RSE 轨须有音色，拒绝 MIDI 占位路径和缺少 SoundbankPatch 的非套鼓音色。无法确认目标机器是否已安装采样 |
| RSE_ELEMENT_CDATA、RSE_ELEMENT_MISSING、RSE_DRUM_OUTPUT | Element/Name 需要普通文本。检查有音高乐器的采样库键和每个套鼓发音的 OutputRSESound |
| PART_CONFIG_INVALID、GPSV_ID_INVALID、LAYOUT_CONFIG_INVALID | 核对大端视图数、设置、轨数、掩码、末尾选择、GPIF 声明与文件 ID、分谱样式和布局长度。布局头不用于推算视图数 |
| GPSV_SEAT_INVALID、GPSV_NOTATION_MISMATCH、GPSV_SYSTEM_RANGE | 逐一核对三元地址、行序、系统首末可见行与小节范围，递进到小节、拍位和 type 10 和弦字形。系统全局行独立处理 |
| TAB_WITHOUT_TUNING、TAB_NOTE_UNMAPPED | 仅对请求 TAB 且有音符的谱表，核实调弦、零基弦号和品位。检查每个声部和装饰音，诊断含视图、轨、谱表、小节和槽 |
| DRUM_CHANNEL、DRUM_ARTICULATION_INVALID、DRUM_ARTICULATION_MISMATCH | GM 鼓通道、轨内发音索引范围和音高映射。索引落在表内时还需有 MIDI 信息才能识别映射冲突 |
| MIDI_DRUM_CHANNEL_RESERVED、MIDI_CHANNEL_CONFLICT、BASS_OCTAVE | 保留通道 9，检查同端口跨轨主副通道冲突及贝斯 MIDI 比弦品实音低八度的情形 |
| BEND_CURVE_INVALID、BEND_RESET_RISK | 检查推弦和摇把曲线数值、偏移次序和范围，跨延音或摇把链断开以及末端残留风险给 WARN |
| `--linear` | 要求有同步点且每小节首拍恰好一处。普通导入允许稀疏点，同一小节递增的不同 Position 给警告。重复遍次、回跳、帧回退、异常速度按线性目标报错 |
| `--min-bpm 30 --max-bpm 300` | 对同步速度及可推算的帧间速度设阈值。OriginalTempo 与谱面差异另报。特殊速度按证据调整 |
| `--audio-seconds S` | 传有效演奏时长，检出接近半速或倍速的比例。估时按四分音符与分段速度，普通反复及数字结尾作简易展开。复杂跳转退回 written 书写时长，不含尾音、渐变速曲线与延长处理。projected_end_s 从最后同步点外推，不能当作音频文件长度 |

体检工具不解码音频、不替代信号误差测量、原谱读音、指法可弹性检查或 GP8 桌面测试。对未知视图编码保留原始数据，找同版本原生样本复核。
