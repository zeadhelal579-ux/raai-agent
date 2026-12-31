# Suggests destinations from recognizable document titles without moving source files.
from pathlib import PurePath

RULES = (
    (
        "11-competitions-and-incubators",
        (
            "bootcamp",
            "submission checklist",
            "ismailia day",
            "incubator",
            "accelerator",
            "competition",
            "مسابقة",
            "حاضنة",
        ),
    ),
    (
        "08-technical-architecture",
        ("architecture", "prototype", "solution test", "hardware", "معمارية", "بروتوتايب"),
    ),
    ("09-ai-experiments", ("dataset", "training", "model evaluation", "benchmark", "تدريب", "تجربة الموديل")),
    ("03-business-model", ("model canvas", "bmc", "نموذج الأعمال")),
    ("02-business-plan", ("feasibility", "business plan", "underwriting", "جدوى", "خطة عمل")),
    ("07-financials", ("finance", "cash flow", "budget", "setup", "pricing", "break even", "تمويل", "أسعار")),
    ("05-interviews", ("interview", "مقابلة", "مقابلات")),
    ("06-surveys-validation", ("validation", "survey", "questionnaire", "استبيان", "خطة التحقق")),
    ("04-market-research", ("market research", "market sizing", "competitor", "تحليل السوق")),
    ("13-team-and-impact", ("impact", "team", "أثر", "فريق")),
    ("12-meetings-and-decisions", ("meeting", "decision log", "محضر", "اجتماع")),
    ("10-presentations", ("presentation", "pitch", "deck", "عرض")),
    ("01-project-overview", ("overview", "brief", "نبذة", "ملخص")),
)


def suggest_folder(filename: str) -> dict | None:
    text = PurePath(filename.replace("\\", "/")).stem.casefold().replace("_", " ").replace("-", " ")
    for folder, aliases in RULES:
        for keyword in aliases:
            if keyword in text:
                return {"relative_path": folder, "matched_term": keyword}
    return None
