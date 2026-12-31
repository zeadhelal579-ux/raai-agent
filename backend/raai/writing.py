"""Select and load the local writing guide for a document request."""

import re
from importlib.resources import files

GUIDE_NAMES = {
    "business-model-canvas": r"business model canvas|bmc|نموذج العمل التجاري|نموذج العمل",
    "business-plan": r"business plan|بزنس بلان|بيزنس بلان|خطة العمل|خطة عمل",
    "pitch-deck": r"pitch deck|pitch presentation|عرض تقديمي|العرض التقديمي|برزنتيشن|بريزنتيشن",
    "executive-summary": r"executive summary|الملخص التنفيذي|ملخص تنفيذي",
    "market-research": r"market research(?: report)?|market study|دراسة السوق|دراسة سوق|ابحاث السوق|ماركت ريسرش",
}
WRITE = re.compile(
    r"^(?:(?:please|ممكن|عايز|عاوز|لو سمحت)\s+)*"
    r"(?:write|draft|create|prepare|generate|make|build|produce|rewrite|update|"
    r"(?:اعمل|اكتب|جهز|طلع|حضر|سوي)(?:لي)?)\s+"
    r"(?:(?:me|us|a|an|the|new|full|complete|raai|raa'i|raay|راعي)\s+)*"
)
PARTIAL = re.compile(r"\b(?:section|slide)\b|(?:القسم|البند|سلايد)", re.IGNORECASE)


def select_guide(message: str) -> dict | None:
    text = message.casefold().translate(str.maketrans("أإآى", "اااي")).replace("ـ", "")
    text = " ".join(text.split()).strip(" .:!?؟")
    intent = WRITE.match(text)
    artifact = text[intent.end() :] if intent else text
    artifact = re.sub(r"^ال(?=[a-z])", "", artifact)
    for key, names in GUIDE_NAMES.items():
        match = re.match(rf"(?:{names})(?!\w)", artifact)
        if match and (intent or match.end() == len(artifact)):
            guide = read_guide(key)
            if PARTIAL.search(artifact[match.end() :]):
                guide["use_outline"] = False
            return guide
    return None


def read_guide(key: str) -> dict:
    content = files("raai").joinpath("writing_guides", f"{key}.md").read_text(encoding="utf-8")
    header, *sections = re.split(r"(?m)^## ", content)
    title, style_line, instructions = header.strip().split("\n\n", 2)
    title_en, title_ar = title.removeprefix("# ").split(" | ", 1)
    blocks = []
    for section in sections:
        heading, search, instructions_for_section = section.strip().split("\n", 2)
        en, ar = heading.split(" | ", 1)
        blocks.append(
            {
                "en": en,
                "ar": ar,
                "search": search.removeprefix("Search: "),
                "instructions": instructions_for_section,
            }
        )
    return {
        "key": key,
        "title_en": title_en,
        "title_ar": title_ar,
        "style": style_line.removeprefix("Style: "),
        "instructions": instructions,
        "sections": blocks,
        "use_outline": True,
    }


def guide_section(guide: dict, label: str) -> dict:
    folded = label.strip().casefold()
    return next((block for block in guide["sections"] if folded in (block["en"].casefold(), block["ar"])), {})
