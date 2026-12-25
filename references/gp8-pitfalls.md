# GP8 实机排错记录

以下按本技能的交付目标制定。实机观察、样本格式与推测分开记录。GP8 的专有视图会随版本变化。小节号面向读者从 1 数，GPIF 的 Bar 与视图地址从 0 数。

## 坑 1 · 2/2、速度单位与半速错印

**症状**　音符和小节全对，回放时长接近录音的两倍或一半。

**根因**　把二分音符速度按四分音符输入，或者仅凭 Cut Time 自动翻倍。拍号、速度符号和录音脉冲是三份独立证据。2/2 与 4/4 每小节都占 4 个四分音符，重音组织不同。

**修复**　按实际播放顺序统计拍数。固定拍号与速度时，分钟数 = 展开小节数 × 每小节该速度单位的拍数 ÷ BPM。通用公式为 `秒数 = Σ(60 × 本段四分音符数 / QPM)`。拍号 n/d 的满小节有 `4n/d` 个四分音符。读 GPIF Tempo/Value 时，第二个整数 1、2、3、4、5 分别对应 QPM 乘数 0.5、1、1.5、2、3。例 `49 4` 表示 𝅗𝅥 = 49，与 `98 2` 都是 98 QPM。若印成 ♩ = 49，8 个 2/2 小节约 39.18 秒，按 𝅗𝅥 = 49 约 19.59 秒。保留用户确认的记谱单位。同步用归一化的四分音符速度。

**验收**　以录音首个有效拍至末个有效拍比较，扣掉空白、倒数和衰减尾音，单列弱起、变速、延长与自由拍。近 2 倍或 0.5 倍先查单位，再查漏反复和版本差异。不靠整曲拉伸掩盖错误。

## 坑 2 · 反复起点突然卡慢

**症状**　前段对齐，进入反复起点瞬间变慢。曾测得同一 Bar 两次起点相隔 29.396 秒，若误作一个 4/4 小节，相当于约 8.16 QPM。原点写入的速度仍接近 98。桌面端对带反复版播放异常，线性版恢复正常。内部计算路径未经单独证实。

**根因**　书写位置与演奏次序不同。同一 Bar 出现多次且 occurrence 不同，跳房子还会令编号回退或跨越。只把 occurrence 清零会把两个时间点压到同一地址。

**修复**　对逐小节内嵌音频版先彻底线性展开，再挂同步点。

1. 用播放器遍历和人工曲式核对生成 `新小节 → 原小节、遍次、原始 tick`。处理跳房子、D.C.、D.S.、Coda、Fine。对每轨每谱表按演奏顺序深拷贝，重分配每次出现的 Bar、Voice、Beat、Note ID，重写引用链 `MasterBar/Bars → Bar/Voices → Voice/Beats → Beat/Notes`。保留 -1 空槽，可复用只读 Rhythm。不要给原来多处共用的 Beat 就地改标记。
2. 清除已展开的 Repeat、AlternateEndings 与已执行的跳转指令。重映射速度、音色等自动化、段落、调拍变化、跨缝 Tie、连线、系统布局及视图。分开检查第一次进入结束句、返回起点、第二结尾的前后音。只修无合法起点或终点的延音。
3. 清除旧同步点。按新的书写顺序写入 MasterTrack/Automations。每小节一个 Position=0 的点，Bar=BarIndex=0…N−1，**BarOccurrence** 全为 0。注意有两个 r。原生结构示意如下。

```xml
<Automation>
  <Type>SyncPoint</Type><Linear>false</Linear><Bar>0</Bar>
  <Position>0</Position><Visible>true</Visible>
  <Value><BarIndex>0</BarIndex><BarOccurrence>0</BarOccurrence>
    <ModifiedTempo>98</ModifiedTempo><OriginalTempo>98</OriginalTempo>
    <FrameOffset>0</FrameOffset>
  </Value>
</Automation>
```

4. 本批原生 GP8 样本的时间基准是每秒 44100 帧，包括内嵌 48 kHz MP3 的样本。实测关系为 `录音秒数 = (FrameOffset − FramePadding) / 44100`。例如首拍在 0.25 秒，可取 FramePadding = −11025、首点 FrameOffset = 0。按绝对时间算各点并独立取整。不要按毫秒、双声道样本数或 MP3 压缩帧计数。其他版本先用相邻点反推验证。
5. OriginalTempo 取该处谱面 QPM。ModifiedTempo = `60 × 两点间四分音符数 × 44100 / ΔFrameOffset`。最后一小节用可靠的末拍速度外推，单列余响。勿给同一个末小节再填 Position=1 来容纳长尾。播放器读回时自行增加的终点不回写。确需播完尾奏时明确约定延长方案。

**验收**　严格递增的 Bar、FrameOffset，零回跳、零重复、无反复导航残留。检查相邻帧差换算速度和写入值。30–300 QPM 是可调警戒线，另查偏离本曲中位速度的突变。对所有接缝前后至少各两小节听辨。稀疏点和同小节多个不同 Position 存在于部分原生谱，区分普通导入检查与本技能逐小节交付约定。

## 坑 3 · 有伴奏、能渲染，GP8 却没有和弦名

**症状**　alphaTab 能读出和弦，桌面谱面完全空白。侧边栏有和弦库存也不能证明拍位已挂名。

**根因**　故障谱同时存在三处差异。和弦全部在第二声部，引用为普通文本，活跃分谱的显示记录为空。三项一起修复，无法由此断定某一项在所有 GP8 版本单独触发故障。

**修复**　把三项视为同一份交付检查。

1. 名称放在目标谱表 **Voice 1**（voice_idx=0）对应拍位的普通 Beat，Voice 2 只放实际伴奏。不要把音轨编号当成声部编号。若要旋律轨上方显示，即使另有伴奏轨，仍在旋律轨挂名。每处只标一次，避免叠加 FreeText。检查共享 ID，复制后再改。
2. Beat 子元素写成 `<Chord><![CDATA[0]]></Chord>`，采用原生顺序，通常位于 ConcertPitchStemOrientation 后、Ottavia 或 Notes 前。引用的是同一谱表 DiagramCollection 中的 Item id。普通 XML 解析后重写容易丢失 CDATA。保留原始 token，或用支持 CDATA 的写入器并对最终 XML 字节复检。纯名称示意如下。

```xml
<Property name="DiagramCollection">
  <Items>
    <Item id="0" name="C/E">
      <Diagram stringCount="6" fretCount="5"/>
      <Chord>
        <KeyNote step="C" accidental="Natural"/>
        <BassNote step="E" accidental="Natural"/>
      </Chord>
    </Item>
  </Items>
</Property>
```

   保留正确的根音、斜线低音及弦数。需要理论转调或显示图时再按样本补 Degree、baseFret、barsStates、Fret、Fingering。完整图用 ShowName=true，按需关 ShowDiagram 和 ShowFingering。DiagramWorkingSet 是编辑用集合，可以保留多个按法。仅给库存加名字无法建立拍位引用。BinaryStylesheet 的 Global/DrawChords、System/drawChordInScore 和 score.gpss 中的图框布局选项要对照同版样本。纯名称样本两项可均关闭。禁止盲改二进制偏移。
3. 核查 `Content/ScoreViews/*.gpsv`。用匹配版本的活跃视图重建对应位置（可调用 `scripts/gpsv_views.py` 为单轨或多轨统一生成 `ScoreViews/*.gpsv`、`PartConfiguration` 与 `LayoutConfiguration`），或通过 GP8 保存后回读。已验证布局是 protobuf。顶层字段 4 为系统，系统 13 为谱行，常用上方分组路径为 11 → 11 → 9。和弦对象字段 9 = 10，地址沿 1 → 1 读取。地址字段 1 为字节串 `10`，2 为轨与谱表，3 为小节，5 内的 1 为本声部 Beat 序号，包含装饰音槽，零值常省略。按实际显示谱行写入，不在五线谱和 TAB 重复添加。新增 Beat 后同时移动原有连线、颤音、休止与段落索引。只含名称的空视图无需填满。保留未知字段，结构不匹配就报告未核验。

**验收**　按引用展开后逐一比对源谱名称、拍点、声部、CDATA、图表及各活跃视图地址，不能只数 XML 标签。看首拍、休止、长音中部、含装饰音和跨行位置。GP8 选目标拍按 `A` 检查“显示和弦名称”。名称、图框、指序分别可控，见[官方和弦说明](https://www.guitar-pro.com/docs/gp8/tools/chords-diagrams)。

## 坑 4 · 和弦进在长休止或延音中间

**症状**　名字提前或延后，拆拍后旋律被重弹，颤音断开或连线错位。

**根因**　Beat 只能在自身起点挂名。原旋律没有该时刻的独立 Beat，改共享对象还会污染别处。

**修复**　以精确分数定位。休止按切入点拆分。长音拆成同弦同品的新音符，前段承接原 destination 并设 origin，后段设 destination 并保留原 origin，中间段两头相连。保留跨小节连接和八度记号。对推弦曲线按时间分段，避免复制起音技法。遇到连音组或无法无损拆开的曲线，先在副本验证，标出未解决项。

**验收**　逐声部及合奏比对所有 MIDI 音符开关、时间、音高、力度、声道、滑音和弯音轨迹。逐项报告原始事件差异。延音边界可能多出同 tick、同轨、同音、同数值的重复颤音控制消息，仅在确认完全幂等后单列，并用相同音源、设置与同步表合成 PCM 逐采样复核。禁止忽略真正的重触发或控制变化。同步表及内嵌音频字节保持不变。

## 坑 5 · 两个声部改音色时一起变

**症状**　主奏换失真，伴奏也跟着换。**根因**　Voice 用于同轨复调，默认共享该轨音色和混音。

**修复**　只需同谱表查看按法时使用 `<Voices>v1 v2 -1 -1</Voices>`，以真实 ID 替换示意值。要求独立音色、静音、声像或导出分轨时创建 Track 2，另配音色、通道、每小节 Bar 与谱表视图。

**验收**　分别独奏、静音并改伴奏音色试听。核对原主奏的播放、声道及自动化，防止复制伴奏后双重发声。

## 坑 6 · alphaTab 通过，桌面端仍异常

**症状**　SVG/PDF 和回读都正确，GP8 打开、切换分谱或播放时表现不同。**根因**　第三方解析器和 GP8 对引用、样式、缓存、同步点的处理存在差异。

**修复**　用同版本、同谱表与相近功能的原生文件对照 ZIP 成员、XML 词法、视图与样式。每次只改必要范围。涉及多种改动时保留可比较的中间版，便于逐项定位。另注意 alphaTab 渲染限制：**以跨行延音（`Tie destination="true"`）开头的小节不可用 `startBar > 1` 单独切片渲染**（易触发内部空引用崩溃），应按整曲一次性渲染再从 `partialRenderFinished` 回调中按 `firstMasterBarIndex` 提取目标谱行 SVG。

**验收**　分别写清结构检查、alphaTab 回读和渲染、试听与 GP8 实机状态。桌面端打开后查默认视图、切换声部、跳播接缝，再另存副本回读，检查引用有无丢失。没有 GP8 时明确记录尚未实机复核。
