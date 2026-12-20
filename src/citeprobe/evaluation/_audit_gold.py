"""Evidence-by-evidence adjudication of the frozen 40-record audit sample."""

from citeprobe.contracts import CitationCategory as C
from citeprobe.contracts import ErrorCauseCode as E

SPOTLIGHT = ("W4-E18", "W4-E04", "W4-E06", "W4-E08", "W3-E15", "W3-E07")

# The extracted quotes are literal, but none cites the target work.
QUOTE_ANCHOR_MISMATCH = {"W2-E07", "W2-E09"}

SNIPPET_SUPPORT = {
    "W2-E09": ("SG-Net (Zhang et al., 2020c)",),
    "W2-E15": ("syntax (Zhang et al. 2020c; Xu et al. 2021)",),
    "W4-E09": (
        "3.5 BLEU and 2.0 MetricX gains with MAPS",
        "We consider five modular prompting strategies: MAPS",
    ),
}

FULLTEXT_SUPPORT = {
    "W2-E09": ((35, SNIPPET_SUPPORT["W2-E09"][0]),),
    "W2-E15": ((131, SNIPPET_SUPPORT["W2-E15"][0]),),
    "W4-E09": (
        (128, "the traces obtained after applying modular translation-specific prompting strategies"),
        (129, "MAPS: a modular process comprising source analysis"),
        (133, "we apply all steps of each selected prompting strategy"),
        (176, "+3.5 BLEU and -2.0 MetricX with MAPS"),
    ),
}

GOLD = {
    "W1-E01": (
        C.Background_Mention,
        E.None_Match,
        "第39段把目标作列入数据选择文献，本文的个性化适应另有实现。",
    ),
    "W1-E02": (
        C.Background_Mention,
        E.None_Match,
        "第51段在相关工作介绍目标作如何区分域内外样本权重，未用于当前方案。",
    ),
    "W1-E03": (
        C.Background_Mention,
        E.None_Match,
        "第8段介绍目标作权重学习，第9段转向本文的双向知识迁移。第2段所摘成本加权短句实际指向陈等人，不能单独证明目标施引。",
    ),
    "W1-E04": (
        C.Background_Mention,
        E.None_Match,
        "第7段将目标作列为实例加权先例，具体对照的是2019年分类器重加权方案，无法确认复用目标作的翻译适应步骤。",
    ),
    "W1-E05": (
        C.Method_Extension,
        E.None_Match,
        "第8段明确把机器翻译批次加权迁移到自动语音识别，第75段给出混合域数据的训练实现。",
    ),
    "W1-E07": (
        C.Background_Mention,
        E.None_Match,
        "第14段列举实例加权、域分类和数据选择。目标作是同年乙项实例加权，切片锚点同年甲项指向另一篇数据选择论文。",
    ),
    "W1-E09": (
        C.Background_Mention,
        E.Self_Or_Coauthor_Boundary,
        "第22和33段把目标作放在实例加权综述分类。目标学者参与署名，不能计入独立第三方。",
    ),
    "W1-E14": (
        C.Background_Mention,
        E.None_Match,
        "第6段区分两篇同年论文，把目标作逐句对训练损失加权的做法置于相关工作。",
    ),
    "W1-E15": (
        C.Method_Extension,
        E.None_Match,
        "第54和63段把批次加权改用于组合泛化实验，并据目标作选择采样比例。",
    ),
    "W1-E16": (
        C.Unknown_No_FullText,
        E.Paywall_Or_Parser_Limitation,
        "冻结样本缺少合法公开正文，标题不能决定对目标作的使用方式。",
    ),
    "W2-E01": (
        C.Background_Mention,
        E.None_Match,
        "引言和第125段并列介绍结构约束语言理解模型，未显示当前图网络复用句法引导结构。",
    ),
    "W2-E02": (
        C.Background_Mention,
        E.None_Match,
        "第18段的引用组用于说明变换器在自然语言处理中的应用，交通预测方案未显示采用目标作。",
    ),
    "W2-E03": (
        C.Background_Mention,
        E.Self_Or_Coauthor_Boundary,
        "第18段仅以目标作支持语言学信息的价值，实验预训练目标承接另一项研究。目标学者的核心合作者参与署名。",
    ),
    "W2-E04": (
        C.Background_Mention,
        E.None_Match,
        "参考编号九绑定目标作，第1段用它说明自注意力的应用范围，量子自注意力方案未采用句法模块。",
    ),
    "W2-E05": (
        C.Unknown_No_FullText,
        E.Paywall_Or_Parser_Limitation,
        "冻结样本缺少可读正文，不能判断目标作在视频定位中的作用。",
    ),
    "W2-E07": (
        C.Background_Mention,
        E.None_Match,
        "第1段末尾以2022年丙项列举开放领域方法，可确认背景提及。系统摘出的同段首句只到2022年甲项，原句虽然可回查，却没有目标作的引文。",
    ),
    "W2-E08": (
        C.Background_Mention,
        E.None_Match,
        "第46段在相关工作并列列举依存树和注意力限制研究，未把目标工作绑定到本文新方案。",
    ),
    "W2-E09": (
        C.Background_Mention,
        E.Implicit_Contrast_Or_Context_Gap,
        "全文第35段与索引短句均将2020c的目标作 SG-Net 列作背景，系统分类正确。第5、39段所摘引句错指同作者的2020a双重协同匹配网络。",
    ),
    "W2-E15": (
        C.Background_Mention,
        E.Self_Or_Coauthor_Boundary,
        "全文第131段与索引短句将目标作列为句法预训练背景。初筛漏切作者与年份之间无逗号的引用锚点，系统没有摘录引句。多位核心合作者参与署名。",
    ),
    "W2-E17": (
        C.Background_Mention,
        E.None_Match,
        "第12段在视觉问答综述中列举变换器在自然语言处理的成功，不构成方法采用。",
    ),
    "W3-E02": (
        C.Method_Extension,
        E.None_Match,
        "第13段明确受目标作启发，把要素拆分改成面向输出表格的格式要素解释和结构化生成。",
    ),
    "W3-E07": (
        C.Resource_Reuse_Only,
        E.Self_Or_Coauthor_Boundary,
        "数据集段落明确复用要素感知标注集构建训练和评测样本。后文另把目标方法用作比较来源，未作自身训练算法。目标学者参与署名。",
    ),
    "W3-E10": (
        C.Background_Mention,
        E.None_Match,
        "第37和39段的代码摘要流程回答函数用途等问题，目标作与其他思维链工作并列，未采用其四要素框架。",
    ),
    "W3-E11": (
        C.Method_Extension,
        E.None_Match,
        "第39段先叙述四要素提取，再把分步摘要迁移到图像查询改写，并明确取消预设的新闻要素类别。",
    ),
    "W3-E12": (
        C.Negative_Or_Limitation,
        E.None_Match,
        "第89和101段把目标提示作为基线复现，第105段报告新法超过该基线，并未把它用作自身框架。",
    ),
    "W3-E13": (
        C.Resource_Reuse_Only,
        E.None_Match,
        "第24段明确使用目标作改进的新闻测试集，第26和31段单独运行目标方法作为基线。",
    ),
    "W3-E14": (
        C.Negative_Or_Limitation,
        E.None_Match,
        "第21段直接质疑四个预设要素能否覆盖人工摘要的多样性，并说明自身基准目标不同。",
    ),
    "W3-E15": (
        C.Method_Extension,
        E.Resource_Vs_Method_Boundary,
        "第31段明确借鉴目标作的新闻要素抽取并改用标记突出实体。第44段同时使用目标作的测试集，资源与方法两条用途并存。",
    ),
    "W3-E16": (
        C.Unknown_No_FullText,
        E.Paywall_Or_Parser_Limitation,
        "冻结样本无可读正文，不能用标题中的要素感知推定方法继承。",
    ),
    "W3-E18": (
        C.Method_Extension,
        E.None_Match,
        "第57和58段将要素感知摘要用于医学任务，与上下文学习和本文方法组合，超出纯基线对比。",
    ),
    "W4-E01": (
        C.Background_Mention,
        E.None_Match,
        "第27段在检索增强对齐的综述中列举翻译等应用，未运行或改动目标作流程。",
    ),
    "W4-E03": (
        C.Background_Mention,
        E.None_Match,
        "第1段仅把目标作列在翻译相关文献中，智能体过程奖励机制没有证据复用目标方法。",
    ),
    "W4-E04": (
        C.Background_Mention,
        E.Survey_Exposition_Overreach,
        "提示工程综述第三节在翻译条目复述知识挖掘、候选生成及选择，没有将这些步骤用作自己的方案。",
    ),
    "W4-E06": (
        C.Negative_Or_Limitation,
        E.Baseline_Comparison_Overreach,
        "第36段将目标作列作对照基线，第41段报告各方法结果。归入基线对比口径，所取原句本身未批评目标作。目标学者参与署名。",
    ),
    "W4-E08": (
        C.Background_Mention,
        E.Survey_Exposition_Overreach,
        "综述第34和35段分别介绍重排和多角度提示，所述十一语对结果来自被综述研究，并非该文独立实验。",
    ),
    "W4-E09": (
        C.Method_Extension,
        E.Resource_Vs_Method_Boundary,
        "第72段的提示模板来自何等人2025年的另一项工作。第128–133段另述执行 MAPS 全部模块化步骤，将翻译推理轨迹用于思考型翻译模型的蒸馏训练。第176段报告 BLEU 最多提高3.5分、MetricX 降低2.0分。",
    ),
    "W4-E10": (
        C.Unknown_No_FullText,
        E.Paywall_Or_Parser_Limitation,
        "冻结样本无可读引文，不能从低资源机器翻译主题推定沿用目标作。",
    ),
    "W4-E13": (
        C.Background_Mention,
        E.None_Match,
        "第11段把目标作列入自动生成提示的相关工作，类比推理流程不见目标方法迁移。",
    ),
    "W4-E16": (
        C.Background_Mention,
        E.None_Match,
        "附录第77段把目标作举为机器翻译应用示例，不是该综述提出的方法扩展。",
    ),
    "W4-E18": (
        C.Background_Mention,
        E.Survey_Exposition_Overreach,
        "第四章第三节第三小节综述知识挖掘、候选生成与选择，未实现新扩展。张倬胜第一作者、王瑞第九作者、赵海末位作者，须同时标明团队合著自引边界。",
    ),
}

# Each pair binds a short, literal excerpt to the frozen paragraph index. An
# empty tuple records that the seed contains no context for that adjudication.
SUPPORT = {
    "W1-E01": ((39, "Chen et al. (2017); Wang et al. (2017), tuning"),),
    "W1-E02": (
        (51, "Wang et al. (2017) propose instance weighting methods for NMT domain adaptation problem"),
    ),
    "W1-E03": (
        (2, "cost weighting Chen et al. (2017), data selection Wang et al. (2017a)"),
        (
            8,
            "Wang et al. (2017a) and Wang et al. (2017b) proposed several sentence and domain weighting methods",
        ),
    ),
    "W1-E04": (
        (
            7,
            "instance (re-) weighting is perhaps one of the oldest and most well known (Wang et al., 2017, 2019)",
        ),
    ),
    "W1-E05": (
        (8, "We adapt this technique for automatic speech recognition."),
        (75, "the training data-set is a combination of in- and out-of-domain data"),
    ),
    "W1-E07": ((14, "instance weighting (Wang et al., 2017b)"), (14, "data selection (Wang et al., 2017a)")),
    "W1-E09": ((33, "There is only one work concerning instance weighting in NMT [2017b]."),),
    "W1-E14": ((6, "Wang et al. (2017b) combine the in-domain and out-of-domain data together"),),
    "W1-E15": (
        (54, "matches the optimal ratio observed by Wang et al. (2017)"),
        (63, "Our approach corresponds most closely to the instance weighting approach"),
    ),
    "W1-E16": (),
    "W2-E01": ((125, "SemBERT [21] and SGNet [22] learn semantics under different linguistic constraints."),),
    "W2-E02": ((18, "natural language processing [53, 54], computer vision [55, 56, 57]"),),
    "W2-E03": (
        (
            18,
            "Linguistic information has been shown effective for language modeling (Xu et al., 2021; Zhang et al., 2020).",
        ),
    ),
    "W2-E04": ((1, "natural language processing [7, 8, 9], speech [10] and emotion analysis [11]"),),
    "W2-E05": (),
    "W2-E07": (
        (
            1,
            "These works mainly focus on building KEPLMs for the open domain based on large-scale KGs (Vulic et al., 2020; Lai et al., 2021; Zhang et al., 2022c).",
        ),
    ),
    "W2-E08": (
        (
            46,
            "constraining self-attention patterns (Strubell et al., 2018; Wang et al., 2019; Zhang et al., 2020)",
        ),
    ),
    "W2-E09": (
        (5, "a sentence in most cases (Zhang et al., 2020a)"),
        (
            39,
            "Zhang et al. (2020a) proposed a hierarchical network that chooses top K answer-related sentences",
        ),
    ),
    "W2-E15": (),
    "W2-E17": ((12, "the success [46, 47, 48, 49, 50, 51] of Transformer in natural language processing"),),
    "W3-E02": ((13, "inspired by Wang et al. (2023b) in the summarization task"),),
    "W3-E07": (
        (12, "we use the Element-aware dataset provided by Wang et al. (2023c)"),
        (25, "we adopt the Element-Aware CNN/DailyMail and BBC XSum"),
    ),
    "W3-E10": (
        (39, "the name of the function, the input parameters that are being accepted by the function"),
    ),
    "W3-E11": (
        (
            39,
            "Thus, we do not predefine the category of keywords that need to be extracted from the expanded query.",
        ),
    ),
    "W3-E12": (
        (89, "We select GPT-3.5 with SumCoT (Wang et al., 2023c) as LLM news summarization baseline."),
        (105, "SliSum applied to GPT-3.5 outperforms SumCoT and Refine on all four datasets."),
    ),
    "W3-E13": (
        (24, "we use an enhanced version of CNN/DM test set introduced by Wang et al. (2023b)"),
        (31, "we compare our model with the latest LLMs, GPT-3+CoT Wang et al. (2023b)"),
    ),
    "W3-E14": (
        (
            21,
            "human-written summaries demonstrate greater diversity and flexibility beyond these four elements",
        ),
    ),
    "W3-E15": (
        (31, "Unlike a prior work [16], our approach solely emphasizes the entities with tokens"),
        (44, "we use the recently released element-aware test set [16]"),
    ),
    "W3-E16": (),
    "W3-E18": (
        (57, "Element Aware Summarization, for the next stage of experiments using uMedSum"),
        (58, "uMedSum’s impact is most pronounced when combined with Element Aware Summarization and ICL"),
    ),
    "W4-E01": ((27, "Specifically, He et al. (2023b); Zhang et al. (2023d);"),),
    "W4-E03": (
        (
            1,
            "translation (Moslem et al., 2023; Wang et al., 2023; Zhang et al., 2023a; Xu et al., 2024; He et al., 2024)",
        ),
    ),
    "W4-E04": (
        (148, "He et al. (2023b) mimics the human translation process"),
        (
            148,
            "It integrates this knowledge to generate multiple possible translations, then selects the best one.",
        ),
    ),
    "W4-E06": (
        (36, "MAPS (He et al., 2024)"),
        (41, "MAPS and Self-Reflec achieve improvements over baseline GPT-3.5-Turbo"),
    ),
    "W4-E08": (
        (
            35,
            "In He et al. (2024), the authors investigate whether LLMs can be guided to mimic professional human translators",
        ),
    ),
    "W4-E09": (
        (44, "“Multi-Aspect Prompting and Selection” (MAPS; He et al., 2024)"),
        (72, "prompt templates reflecting human translators’ reasoning proposed by He et al. (2025)"),
    ),
    "W4-E10": (),
    "W4-E13": (
        (11, "works that perform self-generation in LLM prompting (Sun et al., 2022; He et al., 2023;"),
    ),
    "W4-E16": ((77, "specific domains, such as machine translation (He et al., 2023b)"),),
    "W4-E18": (
        (
            84,
            "He et al. (2023) explored the CoT technique in machine translation and introduced Multi-Aspect Prompting and Selection (MAPS).",
        ),
    ),
}

# A paragraph can contain several distinct works by the same author or team.
# Preserve the exact bibliography fragments that resolve the ambiguous markers.
BIBLIOGRAPHY_SUPPORT = {
    "W1-E03": (
        "Boxing Chen, Colin Cherry, George Foster",
        "2017b. Instance weighting for neural machine translation domain adaptation",
    ),
    "W1-E07": (
        "2017a. Sentence embedding for neural machine translation domain adaptation",
        "2017b. Instance weighting for neural machine translation domain adaptation",
    ),
    "W2-E07": ("2022c. Sg-net: Syntax guided transformer for language representation",),
    "W2-E09": ("2020a. DCMN+: Dual Co-matching Network", "2020c. SG-Net: Syntax guided"),
}
