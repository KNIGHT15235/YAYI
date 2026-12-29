"""Small, explicit output constraints. The user's wording outranks the default outline."""
import re

CHAPTER_COUNT = re.compile(
    r"(?:最多|不超过|至多|只写|只要|限|分为|分成|共|写成|写|分)\s*([1-8一二两三四五六七八])\s*(?:个)?章(?:节)?"
    r"|(?<![第\d])([1-8一二两三四五六七八])\s*(?:个)?章(?:节)?\s*(?:以内|之内)")
LENGTH = re.compile(r"(?<!\d)(\d{3,5})\s*(?:[-—–~～至到]\s*(\d{3,5}))?\s*(?:个)?字")
REPRESENTATIVES = re.compile(
    r"(?:最多|不超过|至多|限|只选|仅选)\s*([1-9]\d?|[一二两三四五六七八九十])\s*篇"
    r"(?:有真实证据的|有原文的|可核验的|可追溯的)?(?:代表性?|核心)?(?:论文|文献|研究|文章)")
NUMERALS = {c: i for i, c in enumerate("零一二三四五六七八九十")}
NUMERALS["两"] = 2


def writing_brief(query):
    brief = {}
    title = re.search(r"《([^《》\n]{2,90})》", query)
    if title and re.search(r"综述|调研|报告", title[1]):
        brief["title"] = title[1]
    match = CHAPTER_COUNT.search(query)
    if match:
        number = match[1] or match[2]
        count = NUMERALS.get(number) or int(number)
        brief["chapters"] = count
        explicit = re.match(r"\s*[：:]\s*([^。；;\n]+)", query[match.end():])
        if explicit:
            labels = [s.strip() for s in re.split(r"[、,，]", explicit[1])]
            if len(labels) == count and all(0 < len(label) <= 42 for label in labels):
                brief["headings"] = labels
    scope = REPRESENTATIVES.search(query)
    # A per-section instruction must never turn into an accidental global cap.
    if scope and not re.search(r"每(?:个)?(?:章|节|类|种|项|年)[^。，,；\n]*$", query[:scope.start()]):
        brief["representative_limit"] = NUMERALS.get(scope[1]) or int(scope[1])
    size = LENGTH.search(query)
    if size:
        low, high = sorted((int(size[1]), int(size[2] or size[1])))
        brief["target_chars"] = [low, high]
    return brief


def fallback_sections(brief):
    topics = [
        ("研究范围与方法分类", "研究对象和技术脉络分别是什么？"),
        ("代表性方法与技术机制", "文献明确描述了哪些主要技术机制？"),
        ("数据集、评价指标与实验口径", "实验设置是否一致，哪些结果可比？"),
        ("跨方法比较与证据综合", "原文能支持哪些有条件的方法比较？"),
        ("局限、争议与研究空白", "本次资料能支持哪些判断，哪些仍未知？"),
        ("结论与后续研究建议", "有哪些有依据的结论和后续研究建议？"),
    ]
    count = brief.get("chapters", len(topics))
    names = brief.get("headings") or {
        1: ["研究问题、证据与局限"],
        2: ["方法与实验对照", "证据局限与建议"],
        3: ["方法演进", "数据与实验对照", "局限与研究方向"],
        4: ["研究范围与代表方法", "数据与实验设置", "比较与局限", "结论与建议"],
        5: ["研究范围", "方法分类", "数据与实验设置", "跨方法比较", "局限与建议"],
        7: [topics[0][0], "文献与纳入范围", *(item[0] for item in topics[1:])],
        8: [topics[0][0], "文献与纳入范围", "研究演进", *(item[0] for item in topics[1:])],
    }.get(count)
    if names:
        return [{"title": name, "description": f"围绕{name}，已取得的原文能回答什么，局限在哪里？"}
                for name in names]
    return [{"title": name, "description": question} for name, question in topics]


def section_guidance(brief, count, index):
    """Text lengths are targets, not factual acceptance criteria."""
    size = brief.get("target_chars")
    if size:
        minimum, maximum = [max(1, n // count) for n in size]
        paragraphs = max(1, min(6, round((minimum + maximum) / 320)))
        length = f"本节正文目标约 {minimum}–{maximum} 字，建议 {paragraphs} 段，以完整表达为准，切勿为凑字数添加论断。"
    else:
        length = "每段100-220中文字符，写4-5段。"
    closing = ("本节在用户指定主题内衔接前文，区分文献结论、证据局限和待验证建议。"
               if index == count - 1 else "本节只回答本节问题，避免提前重复全文总结。")
    return length + "每段附1-5个直接支持的 evidence_ids。" + closing
