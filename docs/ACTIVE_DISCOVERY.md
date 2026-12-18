# 高价值施引论文主动发现实验

> 本文保留开发阶段的原始运行路径。新机器请使用 [v1.0.0 离线复现手册](REPRODUCIBILITY.md)。

## CiteProbe 五组逐条复核 · 2026-12-18

五组共有 162 条，按目标作和施引作题名去重为 142 对。20 个重复对的分类一致。系统标出 7 条采用和 13 条扩展，无单独正向评价。15 条仅用资源，不计正向。代表作与精查对象均经定向筛选，不能据此估计总体比例。

|组别|W1 / W2 / W3|全文|有引句|引句数|采用|扩展|资源|背景|对比或局限|缺全文|
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
|王瑞固定|8 / 18 / 10|35|33|60|0|7|0|26|2|1|
|陈露固定|14 / 14 / 8|35|34|68|1|0|0|32|2|1|
|王瑞自主|11 / 7 / 18|34|33|66|1|2|15|12|4|2|
|陈露自主|17 / 6 / 13|36|32|93|1|3|0|28|4|0|
|林洲汉留出|6 / 5 / 7|16|15|29|4|1|0|9|2|2|

### 如何读这份复核

五组中有 7 条记录触发 `TR-B2-USE` 规则修正，其中 6 条改判为采用或扩展，1 条改判为局限。规则参考了这批样本的表述和跨表断句方式，包含留出组。它们能纠正已见问题，但对不同句式和版面的泛化能力尚未独立验证。

独立复核为 AI 阅读缓存原文后的判断。修复过程中已参考这些复核意见，含留出组，不能用作独立盲测。系统和复核的 111 条标签一致。另有 36 条在背景与比较之间存在分歧，11 条复核无法确认目标引文，系统按背景过滤。6 条缺全文另列。其余 4 条涉及使用性质，逐项裁决见表。没有用人工准确率描述这些结果。

- 王瑞自主 W2-E01 仅可视化比较，未计正向。王瑞固定 W1-E02 报告加入组件后的增益。W2-E02 的 A. Waibel 通过作者档案和本人署名行核验，保留团队表述。
- 陈露固定 W3-E08 跨表共引，限于共同采用建图步骤。陈露自主重新选出 LGESQL、自动评审研究和 SST。另在前期输入回测 PsyEval，确认沿用提示设计，未混入本轮 162 条。
- 王瑞自主 W3-E08 的扩展与采用分歧不改变纳入决定。陈露自主 W1-E05 和林洲汉 W1-E03、W1-E04 按保守口径排除。方法使用不表示个人赞誉。
- 陈露固定 W2-E08 第 3 段确为摘要，前面是作者与单位，目标引用在第 31 段。全文共 156 条，其中 9 条无可用短引。316 条短引均可在指定段落回查，能定位不代表语义归因正确。

### 检索和重放范围

独立缓存从 v2 副本起步，补取缺失数据后以只读重放方式运行。五组共享 v3 快照。SHA-256 为 `dee409aaedd0b7459b2ec7d922bdce3c684ad51faff2e9640d3835edddda660b`。旧版两份缓存哈希未变。各组与另一次运行的选文、候选、解析正文和证据表逐字节一致。覆盖统计和答辩包去除生成时间与轨迹时间后相同。五组报告审计和交付一致性检查均通过。[自主组](../runs/v3_final/auto_v3_release_check_raw/release_check_summary.md)、[固定三篇组](../runs/v3_final/same3_v3_release_check_raw/release_check_summary.md)、[林洲汉组](../runs/v3_final/lin_v3_release_check_raw/release_check_summary.md)与[历史基线](../runs/history_replay_check_raw/release_check_summary.md)分别自检。

王瑞固定 W1 与自主 W2 的 Semantic Scholar 请求返回 404，自主 W1 还遇到分页上限和 OpenAlex 连接失败。陈露自主 W2 遇到 429。林洲汉 W1 双库、W2 OpenAlex 达分页上限。陈露固定运行未见同类检索警告。未命中合著记录不能证明作者独立。

## 五组复跑命令

在仓库根目录执行。仅有代码时请先看 [README](../README.md) 的联网运行说明。以下命令依赖本机 v3 缓存、两份 v2 选文文件和林洲汉输入配置。每次生成新的输出根目录，保留历次结果。

```powershell
$env:PYTHONPATH="src"
$env:LLM_FAST_MODEL="deepseek-chat"
$env:LLM_REASON_MODEL="deepseek-chat"
$out = "runs/recheck_$(Get-Date -Format yyyyMMdd_HHmmss)"
$common = @('--cache-db','.cache/discovery_v3.sqlite3','--replay-from-cache','--out-root',$out,'--part','all')
foreach ($name in 'wang_rui','chen_lu') {
    python -B -m citeprobe run --config "configs/${name}_auto.yaml" --run-id "${name}_same3_v3" --selection-from "runs/${name}_same3_v2_raw/part_a/representative_works.json" @common
    python -B -m citeprobe run --config "configs/${name}_auto.yaml" --run-id "${name}_auto_v3" @common
}
python -B -m citeprobe run --config runs/zhouhan_lin_holdout_raw/survey_input_config.yaml --run-id zhouhan_lin_holdout_v3 @common
python -B -X utf8 -m citeprobe check-release --config configs/wang_rui_auto.yaml --run-dir $out/wang_rui_auto_v3_raw --smoke-config configs/chen_lu_auto.yaml --smoke-run-dir $out/chen_lu_auto_v3_raw --cache-db .cache/discovery_v3.sqlite3 --out-dir $out/auto_v3_release_check_raw --verify-replay --final
python -B -X utf8 -m citeprobe check-release --config configs/wang_rui_auto.yaml --run-dir $out/wang_rui_same3_v3_raw --smoke-config configs/chen_lu_auto.yaml --smoke-run-dir $out/chen_lu_same3_v3_raw --cache-db .cache/discovery_v3.sqlite3 --out-dir $out/same3_v3_release_check_raw --verify-replay --final --selection-from runs/wang_rui_same3_v2_raw/part_a/representative_works.json --smoke-selection-from runs/chen_lu_same3_v2_raw/part_a/representative_works.json
python -B -X utf8 -m citeprobe check-release --config runs/zhouhan_lin_holdout_raw/survey_input_config.yaml --run-dir $out/zhouhan_lin_holdout_v3_raw --cache-db .cache/discovery_v3.sqlite3 --out-dir $out/lin_v3_release_check_raw --verify-replay
```

## 历史实验记录

以下保留各次运行时的版本、数字和当时的解释。v2 的 SG-Net 可视化比较误判、旧合著披露与旧身份判断不作为 v3 结论。

2026 年 12 月 17 日，沿用[旧实验](archive/AUTONOMOUS_REVIEW.md)的两份自主配置。王瑞和陈露各选 3 篇代表作，每篇精查 12 条。两次选文文件一致，六个去重池的规模分别保持不变。按目标作与施引题名比对，72 对中保留 17 对，换入 55 对。LGESQL 同时施引陈露两项工作，按两对记录。

### v1 历史记录 · 结果与对照

| 组别 | 旧样本正向 | 新抽样与切片，沿用原核查规则 | 完整策略正向 | 完整策略中有逐字引句 | 背景或未定位 / 比较或局限 / 未知 |
| --- | ---: | ---: | ---: | ---: | ---: |
| 王瑞 | 0 | 5 | 7 | 33 | 25 / 4 / 0 |
| 陈露 | 0 | 0 | 0 | 34 | 33 / 2 / 1 |

王瑞 W1、W2、W3 各有 2、4、1 对被判为方法扩展。7 对里有 1 对为王瑞参与的团队延续，其他 6 对的施引署名中未见王瑞。配置未提供完整合作网络，无法据此证明团队完全独立。7 对中有 5 对带高引作者指标，均没有会士身份核验命中。若要求“已核验会士署名且实质正向”，两组仍均为 0。方法使用也不能证明某位作者本人发表过赞扬。

对照目录 `*_control_raw` 使用相同的最终切片，离线禁用新增简称扩读并恢复旧的跨句资源判断。与完整策略相比，只有王瑞 W1-E11 和 W3-E01 两条改变类别。另以原解析器和核查器只替换抽样，王瑞 `wang_rui_ranking_raw` 也得到 5 条，期刊版当时只识别为采用。陈露早期试跑后修过 SQL 简称误匹配，表中使用修正后同一批论文对照。

67 对保留逐字引句，比 66 对初始切片命中多 1 对。陈露 W2-E07 在后续章节检索中找到了第 14 段对 ShadowGNN 的回顾。陈露 W2-E08 未获得全文，其余 4 对缺少有效引句。这些记录不能支持负面评价。

### v1 历史记录 · 旧实验为何得到两个零

旧流程先按 Semantic Scholar 的影响力或方法标记、开放性与被引次数排序，再在靠前的候选中补作者指标。12 个名额通常分给 4 条高引作者、4 条方法线索和 4 条对照。对照会刻意抽取缺少开放来源、背景提及或评测资源的论文。这样的样本适合查过滤规则，寻找方法采用时会漏掉长尾候选。

* 旧样本 72 对中，19 对没有全文，另有 4 对未定位到有效引句。剩余 49 对里，43 对归为背景，6 对归为比较或局限。
* Semantic Scholar 在 951 对中提供了 356 对引文片段。王瑞 W1 的接口返回 404，206 对均缺少这一信号。王瑞 W2 的 107 对有片段，其中有 7 对出现操作措辞且未触发比较过滤。旧策略选中 0 对，新策略选中 6 对。LMTurk、语音识别和词元加权三篇在旧排序的下标分别为 19、25、106，下标从 0 开始。
* 陈露的三组共有 187 对有片段，只有 4 对满足同一宽松的措辞规则。核对后分别指向通用指标 JGA、另一篇同姓同年对比学习论文、GPT-3 Codex 和一组图网络前作。筛选命中动作词不代表作者实施了目标方法。
* 旧王瑞 W3-E06 只读到了 MAPS 的背景枚举。后面的实现和结果使用简称，没有重复作者年份。仅靠引用标记附近的文本会漏掉这种证据。

### v1 历史记录 · 改动与取舍

自主模式先对全池检查使用或扩展措辞、目标方法名称及题名相关性。综述和缺少公开全文线索的记录后移。优先考虑 arXiv 与 ACL 等可读取版本，再结合方法标签、片段数量和题名相似度排序。作者指标补查前和最终抽样使用同一套排序。每 12 条中优先为可读且首末作者 h 指数至少 35 或被引至少 5000 的候选安排 3 条，剩余位置对所有候选开放。未向模型提供额外候选全文，片段只用于排序。

| 代表作 | 去重候选 | 旧全文 → 新全文 | 旧初始切片命中 → 新命中 | 与旧样本重合 |
| --- | ---: | ---: | ---: | ---: |
| 王瑞 W1 · SG-Net | 206 | 7 → 12 | 5 → 10 | 1 |
| 王瑞 W2 · Instance Weighting | 157 | 11 → 12 | 11 → 11 | 1 |
| 王瑞 W3 · MAPS | 280 | 10 → 12 | 10 → 12 | 3 |
| 陈露 W1 · SST | 162 | 11 → 12 | 9 → 11 | 3 |
| 陈露 W2 · ShadowGNN | 81 | 9 → 11 | 9 → 10 | 5 |
| 陈露 W3 · Neural Graph Matching Networks | 65 | 5 → 12 | 5 → 12 | 4 |
| 合计 | 951 | 53 → 71 | 49 → 66 | 17 |

初始切片命中指有至少一个正文切片，还需逐字核对。全文获取率从 73.6% 提升到 98.6%。首末作者达到上述指标的记录从 51 对降到 43 对。新样本更偏向开放文献和方法使用，不能用于估计总体正向率，也不能据此计算召回率。策略开发过程中看过两组引文，结果属于同样本池上的探索性验证。

### v1 历史记录 · 证据复查

以下编号均对应新运行。按正文段号回查，区分合著延续、方法采用和个人评价。网页或论文阅读器的页码与段号无关。

* 王瑞 W1-E01 [SG-Net 期刊版](https://arxiv.org/html/2012.13915) 的作者注第 102 段说明它扩展了 AAAI 版本。王瑞本人参与署名，只能作为团队延续。HTML 正文找不到明确引文时，解析器现在会核对与目标文献相连的作者注，跳过联系方式所在行。
* 王瑞 W1-E11 [跨语言阅读理解研究](https://doi.org/10.1609/aaai.v36i10.21407) 第 184 段明确沿用 SG-Net 的末层自注意力，第 21 段说明该工作的跨句多跳关系建模。证据支持组件沿用，不能说整套 SG-Net 都被复现。旧规则把 mT5 只用编码器和另一句的评测资源拼在一起，误判为仅复用资源。新规则要求同句证据，否则交给模型核对。
* 王瑞 W2-E02 [语音识别研究](https://aclanthology.org/2020.lifelongnlp-1.2/) 第 8、15、75 段将机器翻译中的批次加权迁移到语音识别。W2-E06 [上下文翻译研究](https://arxiv.org/html/2509.14031) 第 22 段把整句加权改成词元级损失加权。
* 王瑞 W2-E09 [词级领域适应](https://arxiv.org/html/1906.03129) 第 10、14 段说明句子级加权是新目标函数的特例。[19] 为 Chen 的 Cost Weighting，[20] 才是 Wang 的 Instance Weighting。模糊题名命中现在还需第一作者姓氏佐证。W2-E11 [*-CFQ](https://doi.org/10.1609/aaai.v35i11.17195) 第 54、63 段把调整训练样本权重与原批次加权方法联系起来，属于实验方案的适配。
* 王瑞 W3-E01 [翻译推理研究](https://aclanthology.org/2026.emnlp-main.1302/) 第 44 段关联 MAPS，第 128、129 段说明用模块化翻译生成训练轨迹，第 176、233 段分析结果。背景初判后，只有引文中可对应的方法简称在其他段落重现且伴随操作线索，才触发新增的跨段核查。该文讨论多种策略，不能把全部收益归给 MAPS。
* 王瑞 W2-E05 [LMTurk](https://arxiv.org/html/2112.07522) 第 113 段确实采用加权，第 114 段说明效果不明显。保留为局限对比。Qun Liu 的 ACL 名录身份不改变这一判定。
* 陈露 W1-E04 [对话状态蒸馏研究](https://doi.org/10.1609/aaai.v37i11.26620) 第 22 段回顾 SST，第 144 段将其列作基线。对比学习部分对应另一篇 Chen 2020b。W3-E04 [岗位匹配研究](https://doi.org/10.1007/s40747-025-01834-8) 第 15 段对一组工作作概括性致谢，未证明采用目标模型。

### v1 历史记录 · 实验复现

按 [README](../README.md#3-统一自主调研入口与双模式运行命令) 使用两份自主配置与 `deepseek-chat`。历史基线为提交 `1175d5e` 的 `*_expanded_raw`。本次从旧库的独立副本 `.cache/discovery.sqlite3` 启动，增量抓取公开论文并分批缓存分类。最终产物为 `runs/wang_rui_discovery_final_raw/` 和 `runs/chen_lu_discovery_final_raw/`。每次正式运行按 36 条精查，调试、对照与重复判定另有调用。缓存及全文均留在本地。Wikidata 返回 403，不能据此宣称完成了该来源的头衔核验。


模型调用全部结束后，两次全流程离线重放的选文、候选、全文切片和证据表均逐字节相同。两份 Markdown 报告均仅生成时间有差异。两组共保留 128 处逐字引句。联合自检见 `runs/discovery_final_release_check_raw/release_check_summary.md`。以上为程序校验与原文定向复核，尚无独立人工标注。

---

### v2 历史记录 · 固定选文对照与留出验证

> 本节只说明修复前的结果。王瑞自主组的 SG-Net 误判已在 v3 排除，陈露自主组已重新选文。展示与交付请使用文首 v3 表格。

在完整保留上一轮缓存 `.cache/discovery.sqlite3` 与运行目录 `runs/*_discovery_final_raw` 的前提下，基于独立缓存副本 `.cache/discovery_v2.sqlite3` 完成了五项工程改进与三层递进验证：

1. **PDF 章节标题修复**：合并双栏排版拆分的章节号与跨行标题，并识别无编号小节标题，使非首段引句误标 `Abstract` 的数量从上一轮 `31/128` 降至后续全部五组实验的 `0` 处。
2. **代表作合著者自动继承与高声望席位避让**：从代表作署名自动提取合著者并写入 `CandidatePoolResult.discovered_coauthors`，一方面将高声望预留席位严格留给外部学者团队，另一方面在证据表与报告中自动归入合作团队延续。
3. **在线权威身份核验增强**：按维基媒体基金会规范补齐带联系链接的 `User-Agent` 恢复 `Wikidata` 在线核验，支持单字母缩写署名通过 `Semantic Scholar` 关联 `DBLP` 全名后再核对 `Wikidata`、多机构与介词变体的 `ACL` 名录以及学术主页 `Dr./Prof. + 姓氏` 头衔句式。
4. **选文初筛被引补全与综述降权**：通过 `OpenAlex` 批量 `DOI` 查询补齐初筛被引提示，识别 `DBLP` 缩写顶级刊名并对综述标题降权，消除高引代表作在初筛阶段因零被引提示落选的盲区。
5. **施引摘要线索与探索性动态配额**：在 `OpenAlex` 施引查询中零额外请求附带 `abstract_inverted_index`，并在总预算 `36` 篇不变的前提下按外部采用线索密度动态分配各代表作精查名额（单篇保底 `6` 篇、上限 `18` 篇）。该配额策略标明为探索性机制。

#### v2 · 三层实验对照汇总

| 实验层级与目录 | 代表作范围 | 精查配额 | 取得全文 | 有逐字引句 | 正向影响 | 仅资源复用 | 已核验会士或院士且正向 | 审计违规 |
| --- | --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 王瑞原三篇对照 `wang_rui_same3_v2_raw` | 固定上一轮三篇代表作 | `7 / 18 / 11` | `35` | `33` | `7` | `0` | `1` | `0` |
| 陈露原三篇对照 `chen_lu_same3_v2_raw` | 固定上一轮三篇代表作 | `18 / 11 / 7` | `35` | `34` | `0` | `0` | `0` | `0` |
| 王瑞端到端自主 `wang_rui_auto_v2_raw` | `MAD`、`SG-Net`、`DeepMath-103K` | `12 / 6 / 18` | `34` | `34` | `4` | `15` | `0` | `0` |
| 陈露端到端自主 `chen_lu_auto_v2_raw` | `LGESQL`、`SST`、`SciEval` | `7 / 11 / 18` | `36` | `36` | `1` | `6` | `0` | `0` |
| 林洲汉独立留出 `zhouhan_lin_holdout_raw` | 零标识自动选出三篇代表作 | `8 / 5 / 5` | `17` | `16` | `7` | `0` | `0` | `0` |

#### v2 · 关键发现与边界复核说明

- **固定原六篇对照**：在不更换代表作的严格对照下，王瑞组 `7` 条正向全部来自外部研究团队（原本人参与的期刊延续不再占据高声望席位，新增检出 `W2-E12` 与 `W2-E15` 两篇外部机器翻译方法扩展）。其中 `W2-E02` 末位作者 `A. Waibel` 经缩写全名还原与同篇合著单位佐证，在线核验为 `Wikidata` 实体 `Q14918223` 记录的德国国家科学院院士，首次在自主抽样中实现权威学术头衔与实质方法扩展的交集。陈露原三篇即使将 `SST` 扩至 `18` 席仍为 `0` 条正向，证实此前零命中源于代表作选文缺口而非单纯引文片段缺失。
- **端到端自主调研 v2**：补全初筛被引后，陈露组自动选出跨三个阶段的 `LGESQL`、`SST` 与 `SciEval`，其中 `W3-E08`《PsyEval》在第 `16`、`24` 段明确沿用 `SciEval` 的干扰项生成与问答提示设计方法，同时系统将其余 `6` 篇仅在 `SciEval` 上跑分评测的论文剥离为 `Resource_Reuse_Only`。王瑞组自动选出 `Multi-Agent Debate`、`SG-Net` 与 `DeepMath-103K`，检出 `15` 篇仅使用 `DeepMath-103K` 数据集的 `Resource_Reuse_Only` 记录以及 `W3-E08`《DeepCompress》直接采用其零强化学习训练配方的 `Method_Adoption` 记录。需诚实指出：王瑞 `wang_rui_auto_v2_raw` 中的 `W2-E01` 第 `38` 段系将 `SG-Net` 句法注意力分布与施引论文自身提出的双向注意力作可视化对比，语义更接近对比分析，属于模型分类边界误差，汇报时不应作为核心正向标杆举证。
- **独立授课教师零标识留出验证**：为检验上述策略在未参与调参学者上的泛化能力，仅输入本课程另一位授课教师林洲汉的姓名与所属机构上海交通大学（未提供 `DBLP PID`、`ORCID`、主页或预设论文），通过 `citeprobe survey` 盲测运行 `zhouhan_lin_holdout_raw`。系统自动锁定 `OpenAlex A5024900991` 档案并选出 `A Structured Self-attentive Sentence Embedding`、`Spatial-Spectral Transformer` 与 `RASAT` 三篇代表作，在 `18` 篇精查文献中检出 `7` 条可逐段回查的外部正向引用（含 `5` 条 `Method_Adoption` 与 `2` 条 `Method_Extension`）。
- **离线重放与联合封版自检**：`wang_rui_auto_v2_raw`、`chen_lu_auto_v2_raw` 与 `zhouhan_lin_holdout_raw` 各自的选文、施引候选、全文切片及证据表在 `--replay-from-cache` 断网重放中 SHA-256 全部逐字节一致，联合封版自检 `runs/auto_v2_release_check_raw/release_check_summary.md` 共 `22` 项检查全部通过。
